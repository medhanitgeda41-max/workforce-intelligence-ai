"""Synthetic dataset: seed, safe reset, and the Workforce Imbalance Crisis injection.

Usage:  python -m app.seed            migrate + reset to the calm starting state
        python -m app.seed --if-empty migrate, and seed only when the database is empty
"""
import logging
import sys
from datetime import date, timedelta

import numpy as np

from . import db, world as W
from .engine.metrics import simulate_days

log = logging.getLogger("wfi.seed")
FIRST = ("Adam Aisha Amal Arjun Bilal Carla Dana Daniel Elena Farah Faris George Hana Hassan Ines Ivan Jamal Joana "
         "Karim Kavya Lara Leo Lina Maha Marco Maya Mina Nadia Nikhil Noor Omar Paula Priya Rami Rania Rosa Salma "
         "Samir Sara Tariq Tina Uma Vera Victor Yara Yusuf Zain Zoe").split()
LAST = ("Almeida Bakri Costa Dalvi Esposito Fakhry Grant Haddad Iyer Jaber Khoury Lim Mendes Nasser Okoro Perera "
        "Qureshi Rahman Santos Tanaka Usman Varga Walsh Xavier Younis Zaman").split()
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
    ("overtime_multiplier", "Overtime pay multiplier (demo figure)", 1.25, "x", 1, 2.5)]
ASSUMPTIONS = [
    ("productive_share", "Productive share of a paid hour", W.P),
    ("cross_team_effectiveness", "Output of a qualified person covering another team", .85),
    ("backlog_clear_days", "Days allowed to clear the existing backlog", 10),
    *[(f"demand_bias:{d[1]}", f"Forecast correction for {d[2]}", 1.0) for d in W.DEPARTMENTS]]
TITLES = {1: "Customer enquiry", 2: "Service ticket", 3: "Dispatch request", 4: "Vehicle booking", 5: "Repair order",
          6: "Site visit", 7: "Document batch", 8: "Office request", 9: "Field job", 10: "System ticket",
          11: "Invoice batch", 12: "Purchase file"}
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


def current_anchor() -> date:
    t = date.today()
    return t + timedelta(days=(7 - t.weekday()) % 7)      # this coming Monday


def build(anchor: date, seed: int = 42) -> dict:
    """Generate every row in memory. Same anchor + seed = same dataset."""
    rng = np.random.default_rng(seed)
    hist = [anchor - timedelta(days=W.HISTORY_DAYS - i) for i in range(W.HISTORY_DAYS)]
    week = [anchor + timedelta(days=i) for i in range(7)]
    out = {k: [] for k in ("employees", "employee_skills", "availability", "shifts", "shift_assignments", "tasks",
                           "task_requirements", "workload_records", "productivity_records", "overtime_records",
                           "absence_records", "staffing_requirements")}
    emp_id, shift_id, pattern = 0, 0, {}
    names = set()
    for t in W.TEAMS:
        tid, code, _, dept, shifts, util, open7, roles, rate, mains = t
        for stype, heads in shifts.items():
            for k in range(heads):
                emp_id += 1
                while True:
                    name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                    if name not in names:
                        names.add(name)
                        break
                senior = k % 4 == 0
                off = {(2 * k) % 7, (2 * k + 1) % 7} if open7 else {5, 6}
                pattern[emp_id] = (tid, stype, off)
                exp = int(rng.integers(5, 14) if senior else rng.integers(1, 7))
                out["employees"].append((emp_id, f"EMP-{emp_id:03d}", name, tid, roles[1] if senior else roles[0],
                                         round(rate * (1.25 if senior else 1) * rng.uniform(.96, 1.05), 2), 40, exp,
                                         bool(rng.random() < .55), True))
                sk = {}
                for s in mains:
                    sk[s] = (int(min(5, rng.integers(3, 5) + senior)), bool(W.SKILLS[s - 1][3] and rng.random() < .6))
                cross = {7: ((1, .72), (2, .70)), 8: ((1, .70), (2, .60))}.get(tid, ((1, .15), (2, .10), (12, .15)))
                for s, p in cross:
                    if s not in sk and rng.random() < p:
                        sk[s] = (int(rng.integers(2, 5)), False)
                # Complaint resolution is deliberately scarce: a skill concentration risk.
                if (tid, stype, k) in {(1, "Morning", 0), (1, "Afternoon", 0), (2, "Morning", 0), (7, "Morning", 1), (8, "Morning", 2)}:
                    sk.update({3: (4, True), 1: (4, False), 2: (4, False)})
                out["employee_skills"] += [(emp_id, s, lv, c) for s, (lv, c) in sk.items()]
                out["availability"] += [(emp_id, d, bool(d not in off or rng.random() < .7)) for d in range(7)]
    members = {t[0]: [e for e, p in pattern.items() if p[0] == t[0]] for t in W.TEAMS}

    slot = {}
    for t in W.TEAMS:
        total = sum(t[4].values())
        for d in hist[-28:] + week:
            if not t[6] and d.weekday() >= 5:
                continue
            for stype, heads in t[4].items():
                shift_id += 1
                slot[t[0], d, stype] = shift_id
                out["shifts"].append((shift_id, t[0], d, stype, W.START_HOUR[stype], 8, round(heads / total, 3)))
                if d >= anchor:
                    need = W.base_demand(t) * heads / total / (8 * W.P)
                    out["staffing_requirements"].append((shift_id, round(need, 2), "Seeded baseline: usual demand", ""))

    absent = set()
    for e in pattern:
        if rng.random() < .55:
            s = hist[int(rng.integers(0, W.HISTORY_DAYS - 5))]
            n = int(rng.integers(1, 5))
            kind = "Planned leave" if rng.random() < .6 else "Unplanned absence"
            out["absence_records"].append((e, s, s + timedelta(days=n - 1), kind, "history"))
            absent |= {(e, s + timedelta(days=i)) for i in range(n)}
    for e, (tid, stype, off) in pattern.items():
        for d in hist[-28:] + week:
            if d.weekday() not in off and (e, d) not in absent:
                out["shift_assignments"].append((e, d, slot[tid, d, stype], "roster", False))

    for t in W.TEAMS:
        dem = [W.day_demand(t, d, rng) for d in hist]
        on = [[e for e in members[t[0]] if d.weekday() not in pattern[e][2] and (e, d) not in absent] for d in hist]
        sim = simulate_days(dem, [len(o) for o in on], [len(o) for o in on], 4.0, W.P, 1.0, 1e9)
        for d, o, r in zip(hist, on, sim["days"]):
            out["workload_records"].append((t[0], d, *(round(r[k], 2) for k in ("demand", "capacity", "completed", "backlog", "overtime")), "history", ""))
            left = r["overtime"]
            for e in o:
                if left < .25:
                    break
                h = round(min(1.0, left), 2)
                out["overtime_records"].append((e, d, h, "history"))
                left -= h
        for w in range(12):
            days = range(w * 7, w * 7 + 7)
            hrs = sum(len(on[i]) * 8 for i in days)
            out["productivity_records"].append((t[0], hist[w * 7], int(sum(sim["days"][i]["completed"] for i in days) / 3.2),
                                                hrs, round(rng.uniform(2.3, 3.4), 2), round(rng.uniform(90, 97), 1), round(rng.uniform(2, 5), 1)))

    for i in range(1, 361):
        t = W.TEAMS[(i - 1) % 12]
        done = i % 5 < 3
        created = anchor - timedelta(days=int(rng.integers(10, 70) if done else rng.integers(1, 9)))
        due = created + timedelta(days=int(rng.integers(5, 16)))
        completed = min(created + timedelta(days=int(rng.integers(2, 12))), anchor - timedelta(days=1)) if done else None
        project = next((p[0] for p in W.PROJECTS if p[3] == t[3]), None) if rng.random() < .5 else None
        out["tasks"].append((i, f"TSK-{i:04d}", f"{TITLES[t[0]]} {i:04d}", t[0], project,
                             str(rng.choice(["Low", "Medium", "High", "Urgent"], p=[.25, .45, .22, .08])),
                             int(rng.integers(1, 6)), round(float(rng.uniform(1, 9)), 1),
                             "done" if done else str(rng.choice(["open", "in_progress"])), int(rng.choice(members[t[0]])),
                             created, due, completed, "history"))
        out["task_requirements"].append((i, t[9][0], int(rng.integers(2, 4)), False))
    out["_slots"], out["_pattern"], out["_members"] = slot, pattern, members
    return out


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


def reset(actor: str = "system", anchor: date | None = None) -> dict:
    """Return the demo to its calm starting state in one transaction. Audit logs are kept."""
    anchor = anchor or current_anchor()
    data = build(anchor)
    with db.tx() as conn:
        lock_free(conn)
        conn.execute("TRUNCATE " + ",".join(TABLES) + " RESTART IDENTITY CASCADE")
        for t in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            if conn.execute("SELECT to_regclass(%s) r", (f"{db.SCHEMA}.{t}",)).fetchone()["r"]:
                conn.execute(f"TRUNCATE {t}")
        _copy(conn, "departments", ["id", "code", "name", "weekly_budget"], W.DEPARTMENTS)
        _copy(conn, "teams", ["id", "code", "name", "department_id"], [t[:4] for t in W.TEAMS])
        _copy(conn, "projects", ["id", "code", "name", "department_id"], W.PROJECTS)
        _copy(conn, "skills", ["id", "code", "name", "specialist"], W.SKILLS)
        _copy(conn, "team_requirements", ["team_id", "skill_id", "min_level"],
              [(t, s, lv) for t, r in W.TEAM_REQUIREMENTS.items() for s, lv in r])
        for t in COLS:
            _copy(conn, t, COLS[t].split(), data[t])
        _copy(conn, "operating_rules", ["key", "label", "value", "unit", "min_value", "max_value"], RULES)
        _copy(conn, "planning_assumptions", ["key", "label", "value"], ASSUMPTIONS)
        conn.execute("INSERT INTO demo_state(id,anchor_date) VALUES (1,%s)", (anchor,))
        db.audit(actor, "demo.reset", detail={"anchor": anchor}, conn=conn)
    from .graph_store import graph
    graph().rebuild_base()
    return {k: len(v) for k, v in data.items() if not k.startswith("_")}


def inject_crisis(actor: str = "system") -> dict:
    """Write the simulated surge into the database. Agents are not told: they must find it."""
    with db.tx() as conn:
        lock_free(conn)
        st = conn.execute("SELECT * FROM demo_state WHERE id=1 FOR UPDATE").fetchone()
        if st["crisis_injected"]:
            raise Busy("The crisis is already active. Reset the demo to start again.")
        if st["mode"] != "demo":
            raise Busy("The crisis belongs to the built-in demo. Reset the demo to use it.")
        anchor, rng, rate_rows = st["anchor_date"], np.random.default_rng(7), 0
        for t in W.TEAMS:
            if t[0] not in W.SURGE:
                continue
            rows = conn.execute("SELECT * FROM workload_records WHERE team_id=%s AND work_date>=%s ORDER BY work_date",
                                (t[0], anchor - timedelta(days=W.SURGE_DAYS))).fetchall()
            crew = {}
            for r in conn.execute("SELECT a.work_date, a.employee_id FROM shift_assignments a JOIN shifts s ON s.id=a.shift_id "
                                  "WHERE s.team_id=%s AND a.work_date BETWEEN %s AND %s ORDER BY a.employee_id",
                                  (t[0], rows[0]["work_date"], rows[-1]["work_date"])):
                crew.setdefault(r["work_date"], []).append(r["employee_id"])
            before = conn.execute("SELECT backlog_hours b FROM workload_records WHERE team_id=%s AND work_date<%s "
                                  "ORDER BY work_date DESC LIMIT 1", (t[0], rows[0]["work_date"])).fetchone()["b"]
            dem = [float(r["demand_hours"]) * W.surge_factor(t[0], (anchor - r["work_date"]).days, True) for r in rows]
            n = [len(crew.get(r["work_date"], [])) for r in rows]
            sim = simulate_days(dem, n, n, float(before), W.P, 1.6, 1e9)
            conn.execute("DELETE FROM overtime_records o USING employees e WHERE e.id=o.employee_id AND e.team_id=%s AND o.work_date>=%s",
                         (t[0], rows[0]["work_date"]))
            for r, d in zip(rows, sim["days"]):
                conn.execute("UPDATE workload_records SET demand_hours=%s, completed_hours=%s, backlog_hours=%s, overtime_hours=%s, "
                             "source='crisis_simulation' WHERE id=%s",
                             (round(d["demand"], 2), round(d["completed"], 2), round(d["backlog"], 2), round(d["overtime"], 2), r["id"]))
                left = d["overtime"]
                for e in crew.get(r["work_date"], []):
                    if left < .25:
                        break
                    h = round(min(1.6, left), 2)
                    conn.execute("INSERT INTO overtime_records(employee_id,work_date,hours,source) VALUES (%s,%s,%s,'crisis_simulation')",
                                 (e, r["work_date"], h))
                    left -= h
                    rate_rows += 1
            if W.SURGE[t[0]] > 1:
                conn.execute("UPDATE productivity_records SET on_time_pct=on_time_pct-14 WHERE team_id=%s AND week_start>=%s",
                             (t[0], anchor - timedelta(days=7)))
        # Two contact-centre colleagues and one service-desk colleague are away next week.
        away = [r["id"] for r in conn.execute(
            "SELECT id FROM employees WHERE id IN (3, 7, 17) ORDER BY id")]
        for e in away:
            conn.execute("INSERT INTO absence_records(employee_id,start_date,end_date,kind,source) VALUES (%s,%s,%s,'Unplanned absence','crisis_simulation')",
                         (e, anchor, anchor + timedelta(days=6)))
            conn.execute("DELETE FROM shift_assignments WHERE employee_id=%s AND work_date>=%s", (e, anchor))
        for i in range(361, 421):
            team = 1 if i % 3 else 2
            special = i % 4 == 0
            created = anchor - timedelta(days=int(rng.integers(1, 7)))
            conn.execute("INSERT INTO tasks(id,code,title,team_id,project_id,priority,difficulty,est_hours,status,created_on,due_on,source) "
                         "VALUES (%s,%s,%s,%s,2,%s,%s,%s,'open',%s,%s,'crisis_simulation')",
                         (i, f"TSK-{i:04d}", f"{'Escalated complaint' if special else W.TEAMS[team - 1][2] + ' request'} {i:04d}", team,
                          "Urgent" if special else str(rng.choice(["Medium", "High"])), 5 if special else int(rng.integers(2, 5)),
                          round(float(rng.uniform(2, 5)), 1), created, created + timedelta(days=int(rng.integers(4, 9)))))
            conn.execute("INSERT INTO task_requirements VALUES (%s,%s,%s,%s)", (i, 3 if special else (1 if team == 1 else 2), 3 if special else 2, special))
        conn.execute("UPDATE demo_state SET crisis_injected=true WHERE id=1")
        db.audit(actor, "demo.crisis_injected", detail={"overtime_rows": rate_rows, "absences": len(away), "tasks": 60}, conn=conn)
    from .graph_store import graph
    graph().rebuild_base()
    return {"absences": len(away), "new_tasks": 60, "days_changed": W.SURGE_DAYS}


if __name__ == "__main__":
    logging.basicConfig(level="INFO")
    db.migrate()
    if "--if-empty" in sys.argv and db.one("SELECT 1 FROM demo_state"):
        print("Database already seeded; nothing changed.")
    else:
        print(reset())
