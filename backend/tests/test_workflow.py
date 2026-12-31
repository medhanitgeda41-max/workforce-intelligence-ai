"""LangGraph routing, approval safety, recovery, and the full crisis scenario."""
import psycopg
import pytest
from langgraph.types import Command

from app import agents, db, tools, workflow as W
from app.engine import optimizer as O
from app.schemas import AgentReport, Finding, WorkflowState
from .conftest import decide, status

steps = lambda rid: [t["status"] for t in db.q("SELECT status FROM run_transitions WHERE run_id=%s ORDER BY id", (rid,))]
roster = lambda: db.q("SELECT employee_id,work_date,shift_id FROM shift_assignments ORDER BY 1,2")


def test_routing():
    s = WorkflowState(run_id="R", plan_ids={"a": "1", "b": "2"}, valid={"a": True, "b": False}, plan_round=1)
    assert W.after_risk(s) == "optimise"
    assert W.after_risk(s.model_copy(update={"plan_round": 4})) == "request_approval"
    assert W.after_risk(s.model_copy(update={"plan_round": 4, "valid": {}})) == "intervene"
    assert W.after_monitor(WorkflowState(run_id="R", issue=False)) == "close"
    assert set(W.after_monitor(WorkflowState(run_id="R", issue=True))) == {"skills", "productivity"}
    assert W.after_decision(s.model_copy(update={"decision": "reject"})) == "close"
    assert W.after_verify(s.model_copy(update={"verified": False, "execution_attempt": 1})) == "execute"
    assert W.after_verify(s.model_copy(update={"verified": False, "execution_attempt": 3})) == "intervene"


def test_a_finding_needs_evidence():
    with pytest.raises(ValueError):
        Finding(statement="trust me", evidence_ids=[])


def test_calm_week_needs_no_action(calm, runner):
    rid = runner.start("test", background=False)
    assert status(rid) == "COMPLETED" and not db.q("SELECT 1 FROM workforce_plans")


def test_full_crisis_scenario(crisis, runner):
    before = roster()
    rid = runner.start("test", background=False)
    assert status(rid) == "WAITING_FOR_APPROVAL" and roster() == before            # nothing moves without approval
    # Agents read real records and stored evidence that points at rows that exist.
    assert db.one("SELECT sum(rows_read) n FROM tool_calls WHERE run_id=%s", (rid,))["n"] > 1000
    ev = db.q("SELECT * FROM evidence_records WHERE run_id=%s", (rid,))
    assert len(ev) >= 10
    for e in ev:
        assert db.one(f"SELECT count(*) n FROM {e['source_table']} WHERE id=ANY(%s)", (e["source_record_ids"],))["n"] == len(e["source_record_ids"])
    # Several plans; broken ones rejected and recalculated.
    plans = db.q("SELECT kind,status FROM workforce_plans WHERE run_id=%s", (rid,))
    assert {p["kind"] for p in plans if p["status"] == "valid"} == set(O.KINDS)
    assert any(p["status"] == "rejected_by_risk" for p in plans)
    # Skills and productivity really ran in parallel.
    a, b = (db.one("SELECT started_at s,finished_at f FROM agent_runs WHERE run_id=%s AND agent=%s", (rid, n)) for n in ("Skills and Capability", "Productivity and Workload"))
    assert a["s"] < b["f"] and b["s"] < a["f"]

    req = db.one("SELECT * FROM approval_requests WHERE run_id=%s", (rid,))
    decide(runner, req)
    assert status(rid) == "COMPLETED"
    rows = tools.plan_rows(req["recommended_plan_id"])
    live = {(r["employee_id"], r["work_date"]): r["shift_id"] for r in roster()}
    assert all(live[r["employee_id"], r["work_date"]] == r["to_shift_id"] for r in rows if r["action"] != "assign_task")
    assert db.one("SELECT passed FROM verification_records WHERE run_id=%s", (rid,))["passed"]
    out = db.one("SELECT * FROM learning_outcomes WHERE run_id=%s", (rid,))
    assert out["measured"]["coverage_affected"] > out["no_change"]["coverage_affected"] and out["lessons"]
    assert out["measured"]["demand_hours"] != out["predicted"]["demand_hours"]                 # outcome is not a copy of the forecast
    assert steps(rid)[0] == "MONITORING" and steps(rid)[-3:] == ["EXECUTING", "VERIFYING", "COMPLETED"]
    assert {r["agent"] for r in db.q("SELECT agent FROM agent_runs WHERE run_id=%s", (rid,))} == set(agents.AGENTS)


def test_graph_traces_the_outcome_back_to_source_records(waiting, runner):
    rid, req = waiting
    decide(runner, req)
    edges = {}
    for e in db.q("SELECT src,type,dst FROM graph_edges"):
        if e["type"] == "RECOMMENDATION_ADDRESSES_RISK":            # reads plan -> risk, but the risk came first
            e = {"src": e["dst"], "dst": e["src"]}
        edges.setdefault(e["dst"], set()).add(e["src"])
    seen, front = set(), {f"lesson:{rid}"}
    while front:
        seen |= front
        front = {s for f in front for s in edges.get(f, ())} - seen
    kinds = {x.split(":")[0] for x in seen}
    assert {"outcome", "verification", "execution", "approval", "plan", "risk", "evidence", "workload_records", "shift"} <= kinds


def test_reject_changes_nothing(waiting, runner):
    before = roster()
    decide(runner, waiting[1], "reject")
    assert status(waiting[0]) == "REJECTED" and roster() == before and not db.q("SELECT 1 FROM execution_records")


def test_modification_gives_new_plans_within_the_limits(waiting, runner):
    rid, req = waiting
    decide(runner, req, "modify", limits={"max_changes": 20, "allow_extra_shifts": False})
    assert status(rid) == "WAITING_FOR_APPROVAL"
    new = db.one("SELECT * FROM approval_requests WHERE run_id=%s AND round=2", (rid,))
    m = db.one("SELECT metrics FROM workforce_plans WHERE id=%s", (new["recommended_plan_id"],))["metrics"]
    assert m["changes"] <= 20 and m["extra_shifts"] == 0


def test_execution_refuses_without_a_real_approval(waiting, runner):
    rid, req = waiting
    ex = lambda d: tools.call("Workforce Execution", "execute_approved_plan", {"run_id": rid, "decision_id": d})
    assert "refused" in ex("DEC-FAKE").error
    # Resuming the graph with a made-up value does not get past the approval either.
    with pytest.raises(agents.Refused):
        runner.graph.invoke(Command(resume="DEC-FAKE"), {"configurable": {"thread_id": rid}})
    assert not db.q("SELECT 1 FROM execution_records")


def test_execution_refuses_a_plan_changed_after_approval(waiting, runner, monkeypatch):
    rid, req = waiting
    monkeypatch.setattr(runner, "_go", lambda *a: None)
    d = decide(runner, req)
    db.q("DELETE FROM plan_assignments WHERE plan_id=%s AND seq=1", (req["recommended_plan_id"],))
    r = tools.call("Workforce Execution", "execute_approved_plan", {"run_id": rid, "decision_id": d["decision_id"]})
    assert not r.ok and "not the one the manager approved" in r.error


def test_one_decision_per_request_and_no_double_execution(waiting, runner):
    rid, req = waiting
    d = decide(runner, req)
    with pytest.raises(W.Conflict):
        decide(runner, req)
    before, n = roster(), db.one("SELECT count(*) n FROM execution_records")["n"]
    r = tools.call("Workforce Execution", "execute_approved_plan", {"run_id": rid, "decision_id": d["decision_id"]})
    assert r.ok and r.data["applied"] == 0 and roster() == before and db.one("SELECT count(*) n FROM execution_records")["n"] == n


def test_verification_catches_a_lost_write_and_repairs_it(crisis, runner):
    rid = runner.start("test", fault_drill=True, background=False)
    decide(runner, db.one("SELECT * FROM approval_requests WHERE run_id=%s", (rid,)))
    v = db.q("SELECT passed,mismatches FROM verification_records WHERE run_id=%s ORDER BY attempt", (rid,))
    assert [x["passed"] for x in v] == [False, True] and len(v[0]["mismatches"]) == 1 and status(rid) == "COMPLETED"


def test_conflicting_roster_change_ends_in_human_intervention(waiting, runner):
    rid, req = waiting
    r = next(x for x in tools.plan_rows(req["recommended_plan_id"]) if x["action"] == "reassign_shift")
    db.q("DELETE FROM shift_assignments WHERE employee_id=%s AND work_date=%s", (r["employee_id"], r["work_date"]))
    decide(runner, req)
    assert status(rid) == "REQUIRES_INTERVENTION" and not db.q("SELECT 1 FROM learning_outcomes")


def test_recovery_from_checkpoint_after_a_restart(waiting, runner, monkeypatch):
    rid, req = waiting
    monkeypatch.setattr(runner, "_go", lambda *a: None)          # server dies right after the decision is stored
    decide(runner, req)
    assert status(rid) == "WAITING_FOR_APPROVAL"
    fresh = W.Runner()                                            # a new process
    fresh.recover()
    fresh.wait(rid)
    assert status(rid) == "COMPLETED"


def test_failed_step_is_recorded_and_can_be_resumed(crisis, runner, monkeypatch):
    real = tools.REGISTRY["forecast_staffing_demand"]
    monkeypatch.setitem(tools.REGISTRY, "forecast_staffing_demand", (real[0], lambda a: 1 / 0))
    with pytest.raises(ZeroDivisionError):
        runner.start("test", background=False)
    rid = db.one("SELECT id FROM workflow_runs")["id"]
    assert status(rid) == "FAILED"
    monkeypatch.setitem(tools.REGISTRY, "forecast_staffing_demand", real)
    runner.resume(rid, "test", background=False)
    assert status(rid) == "WAITING_FOR_APPROVAL"
    assert db.one("SELECT count(*) n FROM agent_runs WHERE run_id=%s AND agent='Workforce Monitoring'", (rid,))["n"] == 1    # finished work is not repeated


def test_temporary_database_error_is_retried(crisis, runner, monkeypatch):
    real, calls = tools.REGISTRY["forecast_staffing_demand"], []
    def flaky(a):
        calls.append(1)
        if len(calls) < 3:
            raise psycopg.OperationalError("connection lost")
        return real[1](a)
    monkeypatch.setitem(tools.REGISTRY, "forecast_staffing_demand", (real[0], flaky))
    assert status(runner.start("test", background=False)) == "WAITING_FOR_APPROVAL" and len(calls) == 3


def test_only_one_run_at_a_time(waiting, runner):
    with pytest.raises(W.Conflict):
        runner.start("test", background=False)
