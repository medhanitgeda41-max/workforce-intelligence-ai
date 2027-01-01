"""Optimiser, independent validation and tool safety, on the seeded database."""
import copy

import pytest

from app import context, db, tools
from app.engine import optimizer as O
from app.engine.validation import validate


@pytest.fixture
def c(crisis):
    return context.load()


def check(c, acts, tasks=None):
    return validate(c, acts, tasks or {}, O.evaluate(c, [], [1, 2]), O.evaluate(c, acts, [1, 2]))


def failed(r):
    return {x["key"] for x in r["checks"] if x["severity"] == "fail"}


def solved(c, kind="balanced", limits=None):
    enforce = set()
    for _ in range(4):
        r = O.solve(c, kind, [1, 2], enforce, limits)
        v = check(c, r["actions"])
        if v["passed"]:
            break
        enforce |= set(v["enforce"])
    return r["actions"], v


def test_test_company_size(calm):
    n = lambda t: db.one(f"SELECT count(*) n FROM {t}")["n"]
    assert n("employees") >= 120 and n("departments") == 6 and n("teams") == 12 and n("tasks") >= 300
    assert all(n(t) for t in ("overtime_records", "absence_records", "productivity_records", "staffing_requirements", "availability"))


@pytest.mark.parametrize("kind", list(O.KINDS))
def test_every_kind_reaches_a_valid_plan_that_helps(c, kind):
    acts, v = solved(c, kind)
    base, m = O.evaluate(c, [], [1, 2]), O.evaluate(c, acts, [1, 2])
    assert v["passed"] and m["coverage_affected"] > base["coverage_affected"] and m["overtime_hours"] < base["overtime_hours"]


def test_same_input_gives_the_same_plan(c):
    assert O.solve(c, "balanced", [1, 2], set())["actions"] == O.solve(c, "balanced", [1, 2], set())["actions"]


def test_manager_limits_are_respected(c):
    acts, _ = solved(c, "balanced", {"max_changes": 12, "allow_extra_shifts": False})
    assert 0 < len(acts) <= 12 and all(a["action"] != "extra_shift" for a in acts)
    who = c["emps"][acts[0]["employee_id"]]["code"]
    again, _ = solved(c, "balanced", {"exclude_employees": [who]})
    assert who not in {c["emps"][a["employee_id"]]["code"] for a in again}


def test_validator_rejects_each_kind_of_violation(c):
    good, _ = solved(c)
    move = next(a for a in good if a["action"] == "reassign_shift")
    # Unqualified person
    c2 = copy.deepcopy(c); c2["emps"][move["employee_id"]]["skills"] = {}
    assert "qualifications" in failed(check(c2, good))
    # Absent that day
    c2 = copy.deepcopy(c); c2["emps"][move["employee_id"]]["absent"] = {move["day"]}
    assert "availability" in failed(check(c2, good))
    # Roster differs from the plan
    assert "conflicts" in failed(check(c, [{**move, "from_shift_id": None, "action": "extra_shift"}]))
    # Same person twice on one day
    assert "conflicts" in failed(check(c, [move, move]))
    # Too many hours, too many days
    c2 = copy.deepcopy(c); c2["rules"]["max_week_hours"] = 32
    assert "max_week_hours" in failed(check(c2, good))
    c2 = copy.deepcopy(c); c2["emps"][move["employee_id"]]["prev_streak"] = 6
    extra = {**move, "action": "extra_shift", "from_shift_id": None}; e2 = c2["emps"][move["employee_id"]]; e2["days"] = {d: s for d, s in e2["days"].items() if d != move["day"]}; e2["prev_streak"] = 6
    e2["days"].setdefault(0, move["from_shift_id"])
    assert "max_consecutive_days" in failed(check(c2, [extra]))
    # Lending team drops below its need
    c2 = copy.deepcopy(c); s = c2["slots"][move["from_shift_id"]]; s["need"] = len(s["assigned"])
    assert "min_staffing" in failed(check(c2, good))
    # Too many changes for one person
    c2 = copy.deepcopy(c); c2["rules"]["max_changes_per_person"] = 1
    assert "max_changes_per_person" in failed(check(c2, good))


def test_rest_rule_catches_late_then_early(c):
    late = next(s for s in c["slots"].values() if s["type"] == "Afternoon" and s["team"] == 1 and s["day"] == 0)
    eid = next(e for e, v in c["emps"].items() if v["team"] == 7 and 0 in v["days"] and 1 in v["days"] and c["slots"][v["days"][1]]["type"] == "Morning")
    a = {"action": "reassign_shift", "employee_id": eid, "day": 0, "from_shift_id": c["emps"][eid]["days"][0], "to_shift_id": late["id"], "task_id": None}
    assert "min_rest_hours" in failed(check(c, [a]))


def test_specialist_tasks_only_go_to_certified_people(c):
    acts, _ = solved(c)
    given, left = O.match_tasks(c, tools.specialist_tasks([1, 2]), acts)
    assert given and all(c["emps"][a["employee_id"]]["skills"][3][1] for a in given)


def test_tools_validate_input_permissions_and_leave_an_audit_row(crisis):
    n = db.one("SELECT count(*) n FROM tool_calls")["n"]
    assert not tools.call("Workforce Monitoring", "execute_approved_plan", {"run_id": "RUN-1", "decision_id": "x"}).ok
    assert "Invalid input" in tools.call("Workforce Monitoring", "get_task_backlog", {"team_ids": "everyone"}).error
    assert "Invalid input" in tools.call("Workforce Monitoring", "get_task_backlog", {"nonsense": 1}).error
    assert tools.call("Workforce Monitoring", "get_task_backlog", {}).ok
    assert db.one("SELECT count(*) n FROM tool_calls")["n"] == n + 4


def test_all_required_tools_exist():
    required = """get_workforce_overview get_employee_availability get_employee_skills get_department_staffing get_shift_assignments get_task_backlog
      get_productivity_metrics calculate_overtime forecast_staffing_demand calculate_workload_balance generate_workforce_plans validate_workforce_plan
      create_approval_request record_manager_decision execute_approved_plan verify_workforce_changes record_learning_outcome query_evidence_graph""".split()
    assert set(required) <= set(tools.REGISTRY)
