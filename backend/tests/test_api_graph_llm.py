"""HTTP roles, the Cypher queries on a graph engine, and the LLM number guard."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from app import db, graph_store as G, llm, main
from .conftest import decide, status


@pytest.fixture
def client(waiting, runner, monkeypatch):
    monkeypatch.setattr(main, "runner", runner)      # start-up itself is covered by the deployment checks
    return TestClient(main.app)


def head(client, role, code=""):
    return {"Authorization": "Bearer " + client.post("/auth/sign-in", json={"role": role, "code": code}).json()["token"]}


def test_every_page_endpoint_answers(client, waiting):
    h = head(client, "manager")
    plan = waiting[1]["recommended_plan_id"]
    ev = db.one("SELECT id FROM evidence_records LIMIT 1")["id"]
    for p in ("/state", "/forecast", "/roster", f"/roster?plan_id={plan}", "/attendance", "/runs", f"/runs/{waiting[0]}", f"/plans/{plan}", "/approvals", "/evidence", f"/evidence/{ev}", "/graph", "/graph/status",
              "/executions", "/audit", "/settings", "/health", "/health/ready"):
        assert client.get(p, headers=h).status_code == 200, p
    for e in db.q("SELECT DISTINCT ON (source_table) id FROM evidence_records"):
        assert client.get(f"/evidence/{e['id']}", headers=h).json()["source_records"]


def test_roles(client, waiting):
    rid, req = waiting
    url, body = f"/approvals/{req['id']}/decision", {"decision": "approve", "plan_id": req["recommended_plan_id"]}
    assert client.get("/forecast").status_code == 401 and client.post(url, json=body).status_code == 401
    assert client.get("/forecast", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    viewer = head(client, "viewer")
    for m, p, b in (("post", url, body), ("post", "/runs", {}), ("post", "/company/clear", {}), ("post", "/chat", {"question": "hi"})):
        assert getattr(client, m)(p, json=b, headers=viewer).status_code == 403
    assert client.get("/audit", headers=viewer).status_code == 403
    assert all(p["name"] == p["code"] for p in client.get("/roster", headers=viewer).json()["people"])
    assert "name" not in client.get(f"/plans/{req['recommended_plan_id']}", headers=viewer).json()["changes"][0]
    assert client.post("/auth/sign-in", json={"role": "admin", "code": "wrong"}).status_code == 401
    assert client.put("/settings/rules/max_ot_day", json={"value": 1}, headers=viewer).status_code == 403
    assert client.put("/settings/rules/max_ot_day", json={"value": 1}, headers=head(client, "manager")).status_code == 200          # the demo user may do everything
    admin = head(client, "admin", "test-admin-code")
    assert client.put("/settings/rules/max_ot_day", json={"value": 99}, headers=admin).status_code == 422
    assert client.put("/settings/rules/max_ot_day", json={"value": 1}, headers=admin).status_code == 200


def test_no_pay_or_names_in_the_graph(calm):
    text = json.dumps(db.q("SELECT props FROM graph_nodes WHERE label='Employee'"))
    assert "rate" not in text and db.one("SELECT display_name n FROM employees LIMIT 1")["n"] not in text


class Embedded:
    """Runs the app's own Cypher on FalkorDBLite, an embedded openCypher engine."""
    def __init__(self, g):
        self.g = g

    def prepare(self):
        pass

    def run(self, cypher, **params):
        r = self.g.query(cypher, params)
        names = [h[1] if isinstance(h, (list, tuple)) else h for h in r.header]
        return [dict(zip([n.decode() if isinstance(n, bytes) else n for n in names], row)) for row in r.result_set]


def backend(tmp_path):
    if os.environ.get("TEST_NEO4J_URI"):                     # CI runs this against a real Neo4j server
        from neo4j import GraphDatabase
        return G.Neo4jBackend(GraphDatabase.driver(os.environ["TEST_NEO4J_URI"], auth=("neo4j", os.environ["TEST_NEO4J_PASSWORD"])), "neo4j"), False
    lite = pytest.importorskip("redislite.falkordb_client")
    return Embedded(lite.FalkorDB(str(tmp_path / "g.db")).select_graph("wfi")), True


def test_graph_queries_sync_isolate_and_fall_back(waiting, runner, tmp_path):
    rid, req = waiting
    b, _ = backend(tmp_path)
    if hasattr(b, "prepare"):
        b.prepare()
    b.run("MATCH (n) DETACH DELETE n")
    s = G.GraphStore(b)
    b.run(G.CY_NODE.format(label="Risk"), pid="someone-else", rows=[{"uid": f"risk:{rid}:1", "props": {"name": "secret"}}])
    G.use(s)
    try:
        assert s.sync()["synced"]
        decide(runner, req)                                  # execution, verification and learning write to the graph too
        assert status(rid) == "COMPLETED"
        st = s.status()
        assert st["connected"] and st["pending_sync"] == 0 and st["neo4j_nodes"] == st["outbox_nodes"]
        g = s.neighbourhood([f"risk:{rid}:1"], 1)
        assert g["backend"] == "Neo4j" and "secret" not in json.dumps(g)
        s.error = "off"
        pg = s.neighbourhood([f"risk:{rid}:1"], 1)
        key = lambda x: {(e["src"], e["type"], e["dst"]) for e in x["edges"]}
        assert key(g) == key(pg) and len(key(g)) >= 5 and pg["backend"].startswith("PostgreSQL")
        s.error = None
        s._clear_remote()                                    # a reset must leave other projects alone
        assert b.run(G.CY_COUNT, pid="someone-else")[0]["n"] == 1 and not b.run(G.CY_COUNT, pid=s.pid)
        s.backend = type("Down", (), {"run": lambda *a, **k: 1 / 0, "prepare": lambda *a: None})()
        assert s.sync()["synced"] is False                   # an outage never raises
    finally:
        G.use(None)


def test_unknown_labels_cannot_reach_cypher(calm):
    with pytest.raises(ValueError):
        G.graph().write([("x", "Risk) DETACH DELETE (n", {})], [])


FACTS = ["Contact Centre coverage is 71.6% with 45 changes.", "Balance is 81.1 out of 100.", "Nobody works 44 or more hours.", "Fleet has room to help."]
TEAMS = ["Contact Centre", "Fleet"]


@pytest.fixture
def fake_llm(monkeypatch):
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "_model", lambda: "test-model")
    def reply(r):
        monkeypatch.setattr(llm, "_call", (lambda p: r) if not isinstance(r, Exception) else (lambda p: (_ for _ in ()).throw(r)))
    return reply


def test_llm_text_with_invented_numbers_is_discarded(fake_llm):
    fake_llm({"text": "Coverage is 72% with 45 changes."})
    assert llm.explain("t", FACTS, "fallback")["mode"] == "llm"          # 72 is 71.6 rounded
    fake_llm({"text": "This saves 30% of labour cost."})
    r = llm.explain("t", FACTS, "fallback")
    assert r["mode"] == "rules" and r["text"] == "fallback" and "discarded" in r["note"]
    fake_llm({"text": "Balance is 81.1, well above the limit of 44."})                  # both numbers are real, the comparison is not
    assert "different facts" in llm.explain("t", FACTS, "fallback", TEAMS)["note"]
    fake_llm({"text": "Fleet has 71.6% coverage."})                                      # a real number on the wrong team
    assert llm.explain("t", FACTS, "fallback", TEAMS)["mode"] == "rules"
    fake_llm({"text": "Contact Centre can only fill 72% of its shifts. Fleet has room to help."})
    assert llm.explain("t", FACTS, "fallback", TEAMS)["mode"] == "llm"
    fake_llm(TimeoutError())
    assert llm.explain("t", FACTS, "fallback")["text"] == "fallback"


def test_llm_can_only_choose_listed_checks(fake_llm):
    fake_llm({"chosen": ["graph", "delete_everything"], "why": "x"})
    assert llm.choose("q", {"graph": "look", "high_load": "load"}, {}, [])["chosen"] == ["graph"]


def test_full_run_with_an_llm_that_makes_things_up(crisis, runner, fake_llm):
    fake_llm({"text": "Productivity will improve by 987654%.", "chosen": ["graph"], "why": "ok"})
    rid = runner.start("test", background=False)
    assert status(rid) == "WAITING_FOR_APPROVAL"
    assert "987654" not in json.dumps(db.jsonable(db.q("SELECT output FROM agent_runs")) + db.jsonable(db.q("SELECT brief FROM approval_requests")))
