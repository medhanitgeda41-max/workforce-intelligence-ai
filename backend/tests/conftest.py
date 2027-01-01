import os

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite:////tmp/workforce_test.db")
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret"
for k in ("OPENAI_API_KEY", "LLM_API_KEY", "NEO4J_URI"):
    os.environ[k] = ""
if "test" not in os.environ["DATABASE_URL"]:
    raise SystemExit("Refusing to run: the test database name must contain 'test'")

import itertools
import secrets

import pytest
from fastapi.testclient import TestClient

from app import agents, auth, db
from app.main import app

mail = (f"admin{i}-{secrets.token_hex(3)}@example.com" for i in itertools.count())
PASSWORD = secrets.token_urlsafe(12)


@pytest.fixture(scope="session", autouse=True)
def tables():
    db.Base.metadata.drop_all(db.engine) if db.LITE else None
    db.init_db()


@pytest.fixture(autouse=True)
def straight(monkeypatch):
    """Agents run in the same thread, and limits start at zero."""
    auth._hits.clear()
    monkeypatch.setattr(agents, "start", agents.run)


@pytest.fixture
def new():
    def make(company="Test Hotel"):
        c = TestClient(app)
        c.email = next(mail)
        assert c.post("/api/signup", json={"company": company, "name": "Test Admin", "email": c.email, "password": PASSWORD}).status_code == 200
        return c
    return make


@pytest.fixture
def client(new):
    return new()
