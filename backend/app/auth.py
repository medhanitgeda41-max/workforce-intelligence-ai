"""Sign up, log in, and the demo account. Passwords are stored only as scrypt hashes."""
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque

import jwt
from fastapi import HTTPException, Request, Response
from sqlalchemy.exc import IntegrityError

from .db import Organisation, SessionLocal, User, remove_unused_demos

COOKIE, DEMO, DAY = "workforce_session", "workforce_demo", 86400
SECRET = os.getenv("JWT_SECRET", "")
ONLINE = os.getenv("ENVIRONMENT", "").lower() == "production" or bool(os.getenv("RENDER"))
if len(SECRET) < 32:
    if ONLINE:
        raise RuntimeError("JWT_SECRET must be at least 32 characters")
    SECRET = secrets.token_hex(32)
_hits: dict = defaultdict(deque)


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    return f"{salt}${hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()}"


NOBODY = hash_password(secrets.token_hex(8))           # compared when the email is unknown, so both cases take equally long


def right_password(password: str, stored: str) -> bool:
    return hmac.compare_digest(hash_password(password, (stored or NOBODY).split("$")[0]), stored or NOBODY)


def limit(request: Request, name: str, most: int, seconds: int, everyone=False):
    """A small limit per visitor, so nobody can guess passwords or flood the server."""
    who = "" if everyone else request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")
    q, t = _hits[name, who], time.monotonic()
    while q and t - q[0] > seconds:
        q.popleft()
    if len(q) >= most:
        raise HTTPException(429, "Too many tries. Wait a little and try again.")
    q.append(t)


def start_session(response: Response, user_id: int, demo: bool):
    """Everybody gets the same session. A demo also leaves a key in this browser, because it has no password to come back with."""
    for name, age in ((COOKIE, DAY // 2), *(((DEMO, 400 * DAY),) if demo else ())):
        token = jwt.encode({"sub": str(user_id), "for": name, "exp": int(time.time()) + age}, SECRET, "HS256")
        response.set_cookie(name, token, max_age=age, httponly=True, secure=ONLINE, samesite="lax")


class Me:
    """Who is asking. Every query in the app uses `org_id` from here, never from the browser."""
    def __init__(self, user: User, org: Organisation):
        self.user_id, self.org_id, self.name, self.email = user.id, org.id, user.name, user.email
        self.company, self.demo = org.name, org.is_demo


def maybe_me(request: Request, cookie=COOKIE) -> Me | None:
    try:
        t = jwt.decode(request.cookies.get(cookie, ""), SECRET, algorithms=["HS256"], options={"require": ["exp", "sub"]})
        uid = int(t["sub"])
    except (jwt.PyJWTError, ValueError):
        return None
    if t.get("for", COOKIE) != cookie:
        return None
    with SessionLocal() as db:
        u = db.get(User, uid)
        return Me(u, db.get(Organisation, u.org_id)) if u else None


def me(request: Request) -> Me:
    m = maybe_me(request)
    if not m:
        raise HTTPException(401, "Log in first.")
    return m


def sign_up(company: str, name: str, email: str, password: str, current: Me | None) -> User:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", email) or len(email) > 200:
        raise HTTPException(422, "Write a full email address, like name@company.com.")
    if len(password) < 8:
        raise HTTPException(422, "Use a password of at least 8 characters.")
    try:
        with SessionLocal.begin() as db:
            if current and current.demo:               # keep what was done in the demo: it becomes this person's company
                org, user = db.get(Organisation, current.org_id), db.get(User, current.user_id)
                org.name, org.is_demo = company, False
                user.name, user.email, user.password_hash = name, email, hash_password(password)
            else:
                org = Organisation(name=company)
                db.add(org)
                db.flush()
                user = User(org_id=org.id, name=name, email=email, password_hash=hash_password(password))
                db.add(user)
            db.flush()
    except IntegrityError:
        raise HTTPException(409, "This email already has an account. Log in instead.") from None
    return user


def log_in(email: str, password: str) -> User:
    with SessionLocal() as db:
        u = db.query(User).filter(User.email == email.strip().lower()).one_or_none()
    if not right_password(password, u.password_hash if u else "") or not u:
        raise HTTPException(401, "The email or password is not right.")
    return u


def open_demo() -> User:
    """A new, empty company: the same as a normal account, only without email and password. It is private to this browser."""
    with SessionLocal.begin() as db:
        remove_unused_demos(db)
        org = Organisation(name="Demo company", is_demo=True)
        db.add(org)
        db.flush()
        u = User(org_id=org.id, name="Demo administrator")
        db.add(u)
        db.flush()
    return u
