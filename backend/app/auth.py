"""Controlled demo sign-in with signed tokens and three roles: viewer < manager < admin."""
import hmac
import secrets
import time
from collections import defaultdict, deque

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from .config import settings

RANK = {"viewer": 0, "manager": 1, "admin": 2}
_dev_secret = secrets.token_hex(32)          # development only; production requires JWT_SECRET
_hits: dict[str, deque] = defaultdict(deque)
bearer = HTTPBearer(auto_error=False)


class User(BaseModel):
    name: str
    role: str

    @property
    def actor(self) -> str:
        return f"{self.role}:{self.name}"


def _secret() -> str:
    return settings().jwt_secret or _dev_secret


def issue(role: str) -> dict:
    name = {"viewer": "Judge (view only)", "manager": "Judge (manager)", "admin": "Administrator"}[role]
    now = int(time.time())
    return {"token": jwt.encode({"sub": name, "role": role, "iat": now, "exp": now + 8 * 3600}, _secret(), "HS256"), "name": name, "role": role}


def sign_in(role: str, code: str) -> dict:
    s = settings()
    if role == "admin":
        if not s.admin_access_code:
            raise HTTPException(403, "Administrator sign-in is not enabled on this deployment")
        want = s.admin_access_code
    else:
        if not s.demo_login_enabled:
            raise HTTPException(403, "Demo sign-in is disabled")
        want = s.judge_access_code
    if want and not hmac.compare_digest(code.encode(), want.encode()):
        raise HTTPException(401, "That access code is not correct")
    return issue(role)


def current(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> User:
    if not cred:
        raise HTTPException(401, "Sign in to continue")
    try:
        p = jwt.decode(cred.credentials, _secret(), algorithms=["HS256"], options={"require": ["exp", "sub", "role"]})
        if p["role"] not in RANK:
            raise jwt.InvalidTokenError
        return User(name=p["sub"], role=p["role"])
    except jwt.PyJWTError:
        raise HTTPException(401, "Your session has ended. Sign in again.")


def need(role: str):
    def dep(u: User = Depends(current)) -> User:
        if RANK[u.role] < RANK[role]:
            raise HTTPException(403, f"This needs the {role} role")
        return u
    return dep


def throttle(name: str, limit: int, seconds: int):
    """Small per-address limit for sign-in and other actions that change data."""
    def dep(request: Request):
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        key, now = f"{name}:{fwd or (request.client.host if request.client else '?')}", time.monotonic()
        q = _hits[key]
        while q and now - q[0] > seconds:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(429, "Too many requests. Wait a moment and try again.")
        q.append(now)
    return dep
