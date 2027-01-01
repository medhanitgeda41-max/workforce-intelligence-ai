"""The one company held in the database: its tables, its starting rules, and how it is emptied.

The app starts empty. Every figure it shows comes from files that a person uploaded.
"""
from . import db
from .engine.metrics import PRODUCTIVE_SHARE

RULES = [  # key, label, value, unit, min, max
    ("max_week_hours", "Most scheduled hours per person per week", 48, "hours", 40, 60),
    ("max_ot_day", "Most overtime per person per day", 2, "hours", 0, 4),
    ("min_rest_hours", "Least rest between shifts", 11, "hours", 8, 16),
    ("max_consecutive_days", "Most working days in a row", 6, "days", 4, 7),
    ("max_changes_per_person", "Most schedule changes per person per week", 3, "changes", 1, 5),
    ("min_shift_staff", "Least people on any staffed shift", 1, "people", 1, 5),
    ("coverage_alert_pct", "Investigate when projected coverage falls below", 85, "%", 50, 100),
    ("high_load_hours", "Flag a person's average weekly hours above", 44, "hours", 40, 60),
    ("max_change_share", "Largest share of all changes one person may carry", 15, "%", 5, 50),
    ("overtime_multiplier", "Overtime pay multiplier (check your contract)", 1.25, "x", 1, 2.5)]
ASSUMPTIONS = [
    ("productive_share", "Productive share of a paid hour", PRODUCTIVE_SHARE),
    ("cross_team_effectiveness", "Output of a qualified person covering another team", .85),
    ("backlog_clear_days", "Days allowed to clear the existing backlog", 10)]
TABLES = """attendance_records attendance_sheets learning_outcomes verification_records execution_records approval_decisions approval_requests
 risk_assessments plan_assignments workforce_plans demand_forecasts workforce_alerts evidence_records tool_calls
 agent_runs run_transitions workflow_runs absence_records overtime_records productivity_records workload_records
 task_requirements tasks staffing_requirements shift_assignments availability shifts team_requirements
 employee_skills employees skills projects teams departments operating_rules planning_assumptions demo_state
 graph_edges graph_nodes""".split()


def _copy(conn, table, cols, rows):
    with conn.cursor().copy(f"COPY {table} ({','.join(cols)}) FROM STDIN") as c:
        for r in rows:
            c.write_row([x.item() if hasattr(x, "item") else x for x in r])


COLS = {
    "employees": "id code display_name team_id job_role hourly_rate contract_hours experience_years open_to_extra active",
    "employee_skills": "employee_id skill_id level certified", "availability": "employee_id weekday available",
    "shifts": "id team_id work_date shift_type start_hour hours demand_share",
    "shift_assignments": "employee_id work_date shift_id source is_extra",
    "staffing_requirements": "shift_id required_staff basis run_id",
    "tasks": "id code title team_id project_id priority difficulty est_hours status assignee_id created_on due_on completed_on source",
    "task_requirements": "task_id skill_id min_level certification_required",
    "workload_records": "team_id work_date demand_hours capacity_hours completed_hours backlog_hours overtime_hours source run_id",
    "productivity_records": "team_id week_start tasks_done hours_worked avg_difficulty on_time_pct rework_pct",
    "overtime_records": "employee_id work_date hours source", "absence_records": "employee_id start_date end_date kind source"}


class Busy(RuntimeError):
    pass


def lock_free(conn):
    """Refuse to change the dataset while agents are working on it."""
    conn.execute("SELECT pg_advisory_xact_lock(724002)")
    r = conn.execute("SELECT id FROM workflow_runs WHERE status NOT IN "
                     "('COMPLETED','REJECTED','FAILED','REQUIRES_INTERVENTION','WAITING_FOR_APPROVAL') LIMIT 1").fetchone()
    if r:
        raise Busy(f"{r['id']} is still working. Wait for it to pause or finish, then try again.")


def empty(conn):
    """Delete the loaded company with all its runs and plans. Audit logs and remembered headings stay."""
    lock_free(conn)
    conn.execute("TRUNCATE " + ",".join(TABLES) + " RESTART IDENTITY CASCADE")
    for t in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        if conn.execute("SELECT to_regclass(%s) r", (f"{db.SCHEMA}.{t}",)).fetchone()["r"]:
            conn.execute(f"TRUNCATE {t}")


def clear(actor: str = "system"):
    """Back to an empty app, including the past-forecast checks."""
    with db.tx() as conn:
        empty(conn)
        conn.execute("TRUNCATE forecast_checks, company_parts")
        db.audit(actor, "data.cleared", conn=conn)
    from .graph_store import graph
    graph().rebuild_base()
