"""Loads a fresh planning snapshot (next week) straight from PostgreSQL."""
from collections import defaultdict
from datetime import timedelta

from . import db
from .engine.metrics import SHIFT_HOURS, staff_needed


class NoData(RuntimeError):
    """Nothing has been uploaded yet."""


def rules(conn=None) -> dict:
    return {r["key"]: float(r["value"]) for r in db.q("SELECT key,value FROM operating_rules", conn=conn)}


def assumptions(conn=None) -> dict:
    return {r["key"]: float(r["value"]) for r in db.q("SELECT key,value FROM planning_assumptions", conn=conn)}


def anchor(conn=None, planning=False):
    r = db.one("SELECT anchor_date,mode FROM demo_state WHERE id=1", conn=conn)
    if r and planning and r["mode"] == "setup":
        raise NoData("Your people are set up. Now add the shifts and the daily work.")
    if not r:
        raise NoData("Upload your company's data first.")
    return r["anchor_date"]


MIN_MARKS, MOST_SPARE = 20, .25


def absence_rates(anc, conn=None) -> dict[int, dict]:
    """Share of people who were expected but absent, per team, from the last 28 days of saved attendance.
    Leave is not counted: it is planned, and the roster already knows it."""
    rows = db.q("SELECT s.team_id,count(*) n,count(*) FILTER (WHERE r.status='absent') away FROM attendance_records r JOIN attendance_sheets s ON s.id=r.sheet_id WHERE r.status<>'leave' AND s.work_date>=%s AND s.work_date<%s GROUP BY 1", (anc - timedelta(days=28), anc), conn)
    return {r["team_id"]: {"marks": r["n"], "rate": r["away"] / r["n"]} for r in rows if r["n"] >= MIN_MARKS}


def load(run_id: str | None = None, conn=None) -> dict:
    """With a run_id, staffing need comes from that run's forecast; otherwise from last week's demand."""
    a = anchor(conn, True)
    R, A = rules(conn), assumptions(conn)
    teams = {t["id"]: t for t in db.q("SELECT t.id,t.code,t.name,d.name dept,d.code dept_code FROM teams t JOIN departments d ON d.id=t.department_id ORDER BY t.id", conn=conn)}
    slots = {}
    for s in db.q("SELECT id,team_id,work_date,shift_type,start_hour,demand_share FROM shifts WHERE work_date BETWEEN %s AND %s ORDER BY id", (a, a + timedelta(days=6)), conn):
        slots[s["id"]] = {"id": s["id"], "team": s["team_id"], "day": (s["work_date"] - a).days, "date": s["work_date"].isoformat(),
                          "type": s["shift_type"], "start": s["start_hour"], "share": float(s["demand_share"]), "assigned": []}
    emps = {e["id"]: {"code": e["code"], "team": e["team_id"], "rate": float(e["hourly_rate"]), "extra_ok": e["open_to_extra"], "skills": {}, "days": {},
                      "hours": 0, "avail": [True] * 7, "absent": set(), "avg_hours": 0.0, "prev_start": None, "prev_streak": 0}
            for e in db.q("SELECT id,code,team_id,hourly_rate,open_to_extra FROM employees WHERE active ORDER BY id", conn=conn)}
    for r in db.q("SELECT employee_id,skill_id,level,certified FROM employee_skills", conn=conn):
        emps[r["employee_id"]]["skills"][r["skill_id"]] = (r["level"], r["certified"])
    for r in db.q("SELECT employee_id,weekday,available FROM availability", conn=conn):
        emps[r["employee_id"]]["avail"][(r["weekday"] - a.weekday()) % 7] = r["available"]
    for r in db.q("SELECT employee_id,start_date,end_date FROM absence_records WHERE end_date>=%s AND start_date<=%s", (a, a + timedelta(days=6)), conn):
        emps[r["employee_id"]]["absent"] |= {d for d in range(7) if r["start_date"] <= a + timedelta(days=d) <= r["end_date"]}
    past = defaultdict(dict)
    for r in db.q("SELECT x.employee_id,x.work_date,x.shift_id,s.start_hour FROM shift_assignments x JOIN shifts s ON s.id=x.shift_id WHERE x.work_date BETWEEN %s AND %s ORDER BY x.id",
                  (a - timedelta(days=28), a + timedelta(days=6)), conn):
        e, d = emps[r["employee_id"]], (r["work_date"] - a).days
        if d >= 0:
            slots[r["shift_id"]]["assigned"].append(r["employee_id"])
            e["days"][d] = r["shift_id"]
            e["hours"] += SHIFT_HOURS
        else:
            past[r["employee_id"]][d] = r["start_hour"]
    ot = {r["employee_id"]: float(r["h"]) for r in db.q("SELECT employee_id,sum(hours) h FROM overtime_records WHERE work_date BETWEEN %s AND %s GROUP BY 1", (a - timedelta(days=14), a - timedelta(days=1)), conn)}
    for eid, e in emps.items():
        p = past[eid]
        e["prev_start"] = p.get(-1)
        while -(e["prev_streak"] + 1) in p:
            e["prev_streak"] += 1
        e["avg_hours"] = round((sum(SHIFT_HOURS for d in p if d >= -14) + ot.get(eid, 0)) / 2, 1)
    demand, backlog = {t: [0.0] * 7 for t in teams}, {t: 0.0 for t in teams}
    for r in db.q("SELECT team_id,work_date,demand_hours,backlog_hours FROM workload_records WHERE run_id='' AND work_date BETWEEN %s AND %s ORDER BY work_date", (a - timedelta(days=7), a - timedelta(days=1)), conn):
        demand[r["team_id"]][(r["work_date"] - a).days + 7] = float(r["demand_hours"])
        backlog[r["team_id"]] = float(r["backlog_hours"])
    if run_id:
        fc = db.q("SELECT team_id,work_date,demand FROM demand_forecasts WHERE run_id=%s", (run_id,), conn)
        if not fc:
            raise RuntimeError("This run has no forecast yet")
        for r in fc:
            demand[r["team_id"]][(r["work_date"] - a).days] = float(r["demand"])
    c = {"anchor": a.isoformat(), "slots": slots, "emps": emps, "teams": {k: {"code": t["code"], "name": t["name"], "dept": t["dept"], "dept_code": t["dept_code"]} for k, t in teams.items()},
         "team_req": defaultdict(list), "demand": demand, "backlog": backlog, "rules": R, "assume": A, "absence": absence_rates(a, conn),
         "budgets": {d["name"]: float(d["weekly_budget"]) if d["weekly_budget"] else None for d in db.q("SELECT name,weekly_budget FROM departments ORDER BY id", conn=conn)}}
    for r in db.q("SELECT team_id,skill_id,min_level FROM team_requirements", conn=conn):
        c["team_req"][r["team_id"]].append({"skill_id": r["skill_id"], "min_level": r["min_level"], "certification_required": False})
    return set_need(c, demand)


def set_need(c: dict, demand: dict) -> dict:
    """Staff needed per shift = shift share x (demand + a slice of the backlog) / productive hours per person.

    When enough attendance is saved, the usual absence of the team is added: with 10% away, 10 needed become 11.1 planned."""
    c["demand"] = demand
    for s in c["slots"].values():
        work = demand[s["team"]][s["day"]] + c["backlog"][s["team"]] / c["assume"]["backlog_clear_days"]
        away = min(MOST_SPARE, c["absence"].get(s["team"], {"rate": 0})["rate"])
        s["need"] = round(staff_needed(s["share"] * work, c["assume"]["productive_share"]) / (1 - away), 3)
    return c


def undo(c: dict, actions: list[dict]) -> dict:
    """The same snapshot with a plan's roster changes taken back out: the 'no change' comparison."""
    slots = {i: {**s, "assigned": list(s["assigned"])} for i, s in c["slots"].items()}
    emps = {i: {**e, "days": dict(e["days"])} for i, e in c["emps"].items()}
    for x in actions:
        if x["action"] == "assign_task" or x["employee_id"] not in slots[x["to_shift_id"]]["assigned"]:
            continue
        slots[x["to_shift_id"]]["assigned"].remove(x["employee_id"])
        if x["from_shift_id"] is None:
            emps[x["employee_id"]]["days"].pop(x["day"], None)
            emps[x["employee_id"]]["hours"] -= SHIFT_HOURS
        else:
            slots[x["from_shift_id"]]["assigned"].append(x["employee_id"])
            emps[x["employee_id"]]["days"][x["day"]] = x["from_shift_id"]
    return {**c, "slots": slots, "emps": emps}
