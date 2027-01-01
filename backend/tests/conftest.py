import os
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://wfi:wfi@localhost:5432/wfi_test")
os.environ["ADMIN_ACCESS_CODE"] = "test-admin-code"
for k in ("LLM_PROVIDER", "LLM_API_KEY"):
    os.environ[k] = ""
from datetime import date

import pytest

from app import db, graph_store
from app.workflow import Runner
from . import synthetic

if "test" not in os.environ["DATABASE_URL"]:
    raise SystemExit("Refusing to run: the test database name must contain 'test'")
ANCHOR = date(2027, 1, 4)


@pytest.fixture(scope="session", autouse=True)
def schema():
    db.migrate()
    yield
    db.close()


@pytest.fixture(scope="session")
def runner(schema):
    return Runner()


@pytest.fixture
def calm(schema):
    db.q("UPDATE workflow_runs SET status='FAILED'")
    synthetic.reset("test", ANCHOR)


@pytest.fixture
def crisis(calm):
    synthetic.inject_crisis("test")


@pytest.fixture
def waiting(crisis, runner):
    """A run that has reached the manager."""
    rid = runner.start("test", background=False)
    return rid, db.one("SELECT * FROM approval_requests WHERE run_id=%s", (rid,))


def decide(runner, req, decision="approve", **kw):
    kw.setdefault("plan_id", req["recommended_plan_id"] if decision == "approve" else None)
    return runner.decide(background=False, request_id=req["id"], decision=decision, decided_by="manager:test", role="manager", **kw)


def status(rid):
    return db.one("SELECT status FROM workflow_runs WHERE id=%s", (rid,))["status"]
