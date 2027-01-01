"""Workforce tools. Each one validates its input, talks to PostgreSQL, returns a structured
result, and is written to tool_calls with its duration. An agent can only call the tools
on its own allow-list, and only two tools can change operational records."""
from __future__ import annotations
import hashlib
import json
import logging
import time
import uuid
from datetime import timedelta
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import context, db, world
from .engine import optimizer as opt
from .engine.forecast import forecast
from .engine.metrics import balance_index, skill_match
from .engine.validation import validate
from .graph_store import graph

log = logging.getLogger("wfi.tools")


class ToolResult(BaseModel):
    ok: bool
    tool: str
    data: Any = None
    summary: str = ""
    rows_read: int = 0
    error: str | None = None


class ToolError(RuntimeError):
    """A tool refused or could not complete a request."""


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Empty(In):
    pass


class RunIn(In):
    run_id: str = Field(min_length=4, max_length=40)


class TeamsIn(In):
    team_ids: list[int] = Field(default_factory=list, max_length=50)


class SkillsIn(TeamsIn):
    skill_ids: list[int] = Field(default_factory=list, max_length=50)


class Limits(In):
    """Changes a manager may ask for."""
    max_changes: int | None = Field(None, ge=1, le=200)
    max_extra_cost: float | None = Field(None, ge=0, le=1_000_000)
    allow_extra_shifts: bool = True
    exclude_employees: list[str] = Field(default_factory=list, max_length=50)


Kind = Literal["minimal_change", "cost_optimised", "balanced"]


class PlansIn(RunIn):
    kinds: list[Kind] = Field(default_factory=lambda: list(opt.KINDS), min_length=1)
    target_team_ids: list[int] = Field(min_length=1)
    enforce: dict[str, list[Literal["min_rest_hours", "max_consecutive_days", "max_changes_per_person", "max_change_share"]]] = Field(default_factory=dict)
    limits: Limits = Field(default_factory=Limits)


class PlanIn(In):
    plan_id: str = Field(min_length=4, max_length=40)


class ApprovalIn(RunIn):
    recommended_plan_id: str
    brief: dict


class DecisionIn(In):
    request_id: str
    decision: Literal["approve", "reject", "modify"]
    plan_id: str | None = None
    note: str = Field("", max_length=1000)
    limits: Limits = Field(default_factory=Limits)
    decided_by: str
    role: Literal["manager", "admin"]


class ExecIn(RunIn):
    decision_id: str


class AlertIn(RunIn):
    team_id: int
    kind: str = Field(max_length=60)
    severity: Literal["low", "medium", "high", "critical"]
    message: str = Field(max_length=400)
    evidence_ids: list[str] = Field(min_length=1)


class GraphIn(In):
    uids: list[str] = Field(min_length=1, max_length=50)
    depth: int = Field(1, ge=1, le=6)


REGISTRY: dict[str, tuple[type[BaseModel], Callable]] = {}


def tool(name: str, model: type[BaseModel]):
    def wrap(fn):
        REGISTRY[name] = (model, fn)
        return fn
    return wrap


READ = {"get_workforce_overview", "get_employee_availability", "get_employee_skills", "get_department_staffing", "get_shift_assignments",
        "get_task_backlog", "get_productivity_metrics", "calculate_overtime", "calculate_workload_balance", "get_attendance", "query_evidence_graph"}
ALLOWED = {
    "Workforce Monitoring": READ | {"create_workforce_alert"},
    "Skills and Capability": READ, "Productivity and Workload": READ,
    "Workforce Forecasting": READ | {"forecast_staffing_demand"},
    "Workforce Optimisation": READ | {"generate_workforce_plans"},
    "Risk and Compliance": READ | {"validate_workforce_plan"},
    "Human Approval": READ | {"create_approval_request", "record_manager_decision"},
    "Workforce Execution": {"execute_approved_plan"},
    "Independent Verification": READ | {"verify_workforce_changes"},
    "Learning and Feedback": READ | {"record_learning_outcome", "create_workforce_alert"}}


def call(agent: str, name: str, args: dict, run_id: str | None = None, agent_run_id: int | None = None) -> ToolResult:
    """The only way agents reach data. Always leaves an audit row, also on failure."""
    t0 = time.perf_counter()
    crash: Exception | None = None
    try:
        if name not in ALLOWED.get(agent, set()):
            raise ToolError(f"{agent} is not allowed to use {name}")
        model, fn = REGISTRY[name]
        data, summary, rows = fn(model(**args))
        res = ToolResult(ok=True, tool=name, data=db.jsonable(data), summary=summary, rows_read=rows)
    except ValidationError as e:
        res = ToolResult(ok=False, tool=name, error=f"Invalid input: {e.errors()[0]['loc']} {e.errors()[0]['msg']}")
    except ToolError as e:
        res = ToolResult(ok=False, tool=name, error=str(e))
    except Exception as e:          # logged, then re-raised so the workflow can retry
        res, crash = ToolResult(ok=False, tool=name, error=type(e).__name__), e
    ms = int((time.perf_counter() - t0) * 1000)
    small = {k: v for k, v in args.items() if k != "brief"}
    db.q("INSERT INTO tool_calls(run_id,agent_run_id,agent,tool,input,ok,rows_read,summary,error,duration_ms) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
         (run_id, agent_run_id, agent, name, db.J(small), res.ok, res.rows_read, res.summary, res.error, ms))
    if crash:
        raise crash
    return res


# ---------------------------------------------------------------- read tools
@tool("get_workforce_overview", Empty)
def get_workforce_overview(_: Empty):
    c = context.load()
    m = opt.evaluate(c, [], list(c["teams"]))
    tasks = db.one("SELECT count(*) FILTER (WHERE status<>'done') open, count(*) FILTER (WHERE status<>'done' AND assignee_id IS NULL) unassigned, "
                   "count(*) FILTER (WHERE status<>'done' AND due_on<%s) overdue FROM tasks", (c["anchor"],))
    away = sum(1 for e in c["emps"].values() if e["absent"])
    n = len(c["emps"])
    data = {"employees": n, "available": n - away, "away": away, "coverage": m["coverage_overall"], "balance_index": m["balance_index"],
            "projected_overtime": m["overtime_hours"], "tasks": tasks, "per_team": m["per_team"], "week_start": c["anchor"]}
    return data, f"{n} employees, {m['coverage_overall']}% of needed shifts covered next week", n + len(c["slots"])


@tool("get_attendance", TeamsIn)
def get_attendance(a: TeamsIn):
    """The newest saved attendance sheet of each team. Counts only: no one is named or rated."""
    rows = db.q("SELECT DISTINCT ON (s.team_id) s.id,s.team_id,t.name team,s.work_date FROM attendance_sheets s JOIN teams t ON t.id=s.team_id "
                "WHERE %s::int[]='{}' OR s.team_id=ANY(%s) ORDER BY s.team_id,s.work_date DESC", (a.team_ids, a.team_ids))
    rec = db.q("SELECT id,sheet_id,status FROM attendance_records WHERE sheet_id=ANY(%s) ORDER BY id", ([r["id"] for r in rows],))
    out = []
    for r in rows:
        mine = [x for x in rec if x["sheet_id"] == r["id"]]
        here = sum(x["status"] in ("present", "late") for x in mine)
        out.append({"team_id": r["team_id"], "team": r["team"], "date": r["work_date"], "listed": len(mine), "present": here, "away": len(mine) - here, "record_ids": [x["id"] for x in mine]})
    return out, f"{len(out)} attendance sheets read" if out else "No attendance sheet has been saved", len(rec)


@tool("get_department_staffing", TeamsIn)
def get_department_staffing(a: TeamsIn):
    c = context.load()
    m = opt.evaluate(c, [], list(c["teams"]))
    out = []
    for tid, t in c["teams"].items():
        if a.team_ids and tid not in a.team_ids:
            continue
        sl = [s for s in c["slots"].values() if s["team"] == tid]
        need, have = sum(s["need"] for s in sl), sum(len(s["assigned"]) for s in sl)
        out.append({"team_id": tid, "team": t["name"], "department": t["dept"], "staff": sum(e["team"] == tid for e in c["emps"].values()),
                    "needed_shifts": round(need, 1), "rostered_shifts": have, "coverage": m["per_team"][str(tid)]["coverage"],
                    "utilisation": m["per_team"][str(tid)]["utilisation"], "short_shifts": round(sum(max(0, s["need"] - len(s["assigned"])) for s in sl), 1),
                    "shift_ids": [s["id"] for s in sl], "worst_shift": min((round(100 * min(1, len(s["assigned"]) / s["need"])) for s in sl if s["need"] > 0), default=100)})
    return out, f"Staffing for {len(out)} teams, planning week from {c['anchor']}", len(c["slots"])


@tool("get_shift_assignments", TeamsIn)
def get_shift_assignments(a: TeamsIn):
    c = context.load()
    out = [{"shift_id": s["id"], "team_id": s["team"], "team": c["teams"][s["team"]]["name"], "date": s["date"], "shift": s["type"], "needed": round(s["need"], 1),
            "assigned": len(s["assigned"]), "gap": round(max(0, s["need"] - len(s["assigned"])), 1)} for s in c["slots"].values() if not a.team_ids or s["team"] in a.team_ids]
    n = sum(s["gap"] >= 1 for s in out)
    return out, f"{len(out)} shifts read, {n} are short by one person or more", len(out)


@tool("get_employee_availability", TeamsIn)
def get_employee_availability(a: TeamsIn):
    c = context.load()
    out = [{"employee_id": i, "code": e["code"], "team_id": e["team"], "scheduled_hours": e["hours"], "days_absent": len(e["absent"]),
            "free_days": sum(1 for d in range(7) if d not in e["days"] and d not in e["absent"] and e["avail"][d]), "open_to_extra": e["extra_ok"], "avg_week_hours": e["avg_hours"]}
           for i, e in c["emps"].items() if not a.team_ids or e["team"] in a.team_ids]
    away = [e for e in out if e["days_absent"]]
    ids = [r["id"] for r in db.q("SELECT id FROM absence_records WHERE employee_id=ANY(%s) AND end_date>=%s ORDER BY id", ([e["employee_id"] for e in away], c["anchor"]))]
    return {"employees": out, "away": [e["code"] for e in away], "absence_record_ids": ids}, f"{len(out)} people checked, {len(away)} away next week", len(out)


@tool("get_employee_skills", SkillsIn)
def get_employee_skills(a: SkillsIn):
    rows = db.q("SELECT e.id employee_id,e.code,e.team_id,s.id skill_id,s.name skill,s.specialist,es.level,es.certified FROM employee_skills es JOIN employees e ON e.id=es.employee_id "
                "JOIN skills s ON s.id=es.skill_id WHERE (%s::int[]='{}' OR s.id=ANY(%s)) AND (%s::int[]='{}' OR e.team_id=ANY(%s)) ORDER BY s.id,e.id",
                (a.skill_ids, a.skill_ids, a.team_ids, a.team_ids))
    return rows, f"{len(rows)} skill records for {len({r['employee_id'] for r in rows})} people", len(rows)


def open_tasks(team_ids: list[int] | None = None, unassigned_only=False, conn=None) -> list[dict]:
    rows = db.q("SELECT t.id,t.code,t.title,t.team_id,t.priority,t.difficulty,t.est_hours::float est_hours,t.due_on,t.assignee_id,"
                "COALESCE(json_agg(json_build_object('skill_id',r.skill_id,'min_level',r.min_level,'certification_required',r.certification_required)) FILTER (WHERE r.task_id IS NOT NULL),'[]') requirements "
                "FROM tasks t LEFT JOIN task_requirements r ON r.task_id=t.id WHERE t.status<>'done' AND (%s::int[]='{}' OR t.team_id=ANY(%s)) GROUP BY t.id ORDER BY t.id",
                (team_ids or [], team_ids or []), conn)
    return [r for r in rows if not (unassigned_only and r["assignee_id"])]


def specialist_tasks(team_ids, conn=None) -> list[dict]:
    return [t for t in open_tasks(team_ids, True, conn) if any(r["certification_required"] for r in t["requirements"])]


@tool("get_task_backlog", TeamsIn)
def get_task_backlog(a: TeamsIn):
    anc = context.anchor()
    tasks = open_tasks(a.team_ids)
    out = {}
    for t in tasks:
        o = out.setdefault(t["team_id"], {"open": 0, "unassigned": 0, "overdue": 0, "specialist_unassigned": 0, "hours": 0.0, "task_ids": []})
        o["open"] += 1
        o["hours"] = round(o["hours"] + t["est_hours"], 1)
        o["overdue"] += t["due_on"] < anc
        if not t["assignee_id"]:
            o["unassigned"] += 1
            if any(r["certification_required"] for r in t["requirements"]):
                o["specialist_unassigned"] += 1
                o["task_ids"].append(t["id"])
    hist = db.q("SELECT id,team_id,work_date,demand_hours::float demand,backlog_hours::float backlog,capacity_hours::float capacity FROM workload_records WHERE run_id='' AND work_date>=%s "
                "AND (%s::int[]='{}' OR team_id=ANY(%s)) ORDER BY team_id,work_date", (anc - timedelta(days=35), a.team_ids, a.team_ids))
    for tid in {h["team_id"] for h in hist}:
        s = [h for h in hist if h["team_id"] == tid]
        o = out.setdefault(tid, {"open": 0, "unassigned": 0, "overdue": 0, "specialist_unassigned": 0, "hours": 0.0, "task_ids": []})
        last, prior = s[-7:], s[:-14]
        d1, d0 = sum(x["demand"] for x in last), sum(x["demand"] for x in prior) / max(1, len(prior)) * 7
        o.update(backlog_hours=s[-1]["backlog"], backlog_week_ago=s[-8]["backlog"], demand_change_pct=round(100 * (d1 / d0 - 1), 1) if d0 else 0.0,
                 demand_last_week=round(d1, 1), demand_usual_week=round(d0, 1), record_ids=[x["id"] for x in last])
    return out, f"{len(tasks)} open tasks, {sum(not t['assignee_id'] for t in tasks)} without an owner", len(tasks) + len(hist)


@tool("get_productivity_metrics", TeamsIn)
def get_productivity_metrics(a: TeamsIn):
    rows = db.q("SELECT p.id,p.team_id,t.name team,week_start,tasks_done,hours_worked::float hours,avg_difficulty::float difficulty,on_time_pct::float on_time,rework_pct::float rework "
                "FROM productivity_records p JOIN teams t ON t.id=p.team_id WHERE (%s::int[]='{}' OR team_id=ANY(%s)) ORDER BY team_id,week_start", (a.team_ids, a.team_ids))
    out = []
    for tid in dict.fromkeys(r["team_id"] for r in rows):
        s = [r for r in rows if r["team_id"] == tid]
        last, prior = s[-1], s[-9:-1]
        pace = lambda r: r["tasks_done"] / r["hours"] * 100
        if not prior:
            continue
        usual = sum(map(pace, prior)) / len(prior)
        out.append({"team_id": tid, "team": last["team"], "tasks_per_100h": round(pace(last), 1), "usual_tasks_per_100h": round(usual, 1), "pace_change_pct": round(100 * (pace(last) / usual - 1), 1),
                    "on_time": last["on_time"], "usual_on_time": round(sum(r["on_time"] for r in prior) / len(prior), 1), "difficulty": last["difficulty"], "rework": last["rework"],
                    "record_ids": [last["id"]] + [r["id"] for r in prior[-3:]]})
    return out, f"Weekly output for {len(out)} teams over {len(rows) // max(1, len(out))} weeks", len(rows)


@tool("calculate_overtime", TeamsIn)
def calculate_overtime(a: TeamsIn):
    anc, high = context.anchor(), context.rules()["high_load_hours"]
    rows = db.q("SELECT o.id,o.employee_id,e.code,e.team_id,o.work_date,o.hours::float hours FROM overtime_records o JOIN employees e ON e.id=o.employee_id WHERE o.work_date>=%s "
                "AND (%s::int[]='{}' OR e.team_id=ANY(%s)) ORDER BY o.id", (anc - timedelta(days=28), a.team_ids, a.team_ids))
    out = {}
    for r in rows:
        t = out.setdefault(r["team_id"], {"last_week": 0.0, "usual_week": 0.0, "record_ids": []})
        if (anc - r["work_date"]).days <= 7:
            t["last_week"] += r["hours"]
            t["record_ids"].append(r["id"])
        elif (anc - r["work_date"]).days > 14:
            t["usual_week"] += r["hours"] / 2
    for t in out.values():
        t["last_week"], t["usual_week"] = round(t["last_week"], 1), round(t["usual_week"], 1)
    c = context.load()
    near = [{"code": e["code"], "team_id": e["team"], "avg_week_hours": e["avg_hours"]} for e in c["emps"].values()
            if e["avg_hours"] >= high and (not a.team_ids or e["team"] in a.team_ids)]
    return {"teams": out, "high_load_people": near, "threshold": high}, f"{sum(t['last_week'] for t in out.values()):.0f} overtime hours last week; {len(near)} people average {high:.0f}+ hours", len(rows)


@tool("calculate_workload_balance", Empty)
def calculate_workload_balance(_: Empty):
    c = context.load()
    m = opt.evaluate(c, [], list(c["teams"]))
    teams = [{"team_id": int(k), "team": v["team"], "department": v["department"], "utilisation": v["utilisation"]} for k, v in m["per_team"].items()]
    ids = [r["id"] for r in db.q("SELECT id FROM workload_records WHERE run_id='' AND work_date>=%s ORDER BY id", (context.anchor() - timedelta(days=7),))]
    return {"index": balance_index([t["utilisation"] for t in teams]), "teams": teams, "record_ids": ids}, f"Workload balance {m['balance_index']} out of 100", len(ids)


@tool("query_evidence_graph", GraphIn)
def query_evidence_graph(a: GraphIn):
    g = graph().neighbourhood(a.uids, a.depth)
    return g, f"{len(g['nodes'])} nodes and {len(g['edges'])} links from {g['backend']}", len(g["nodes"])


# ---------------------------------------------------------------- calculation tools
@tool("create_workforce_alert", AlertIn)
def create_workforce_alert(a: AlertIn):
    if len(db.q("SELECT id FROM evidence_records WHERE id=ANY(%s) AND run_id=%s", (a.evidence_ids, a.run_id))) != len(set(a.evidence_ids)):
        raise ToolError("An alert must cite evidence stored for this run")
    r = db.one("INSERT INTO workforce_alerts(run_id,team_id,kind,severity,message,evidence_ids) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
               (a.run_id, a.team_id, a.kind, a.severity, a.message, db.J(a.evidence_ids)))
    return {"alert_id": r["id"]}, f"{a.severity} alert: {a.message}", 1


@tool("forecast_staffing_demand", RunIn)
def forecast_staffing_demand(a: RunIn):
    anc, bias = context.anchor(), context.assumptions()
    rows = db.q("SELECT w.id,w.team_id,w.work_date,w.demand_hours::float d,t.name,dp.code dept FROM workload_records w JOIN teams t ON t.id=w.team_id JOIN departments dp ON dp.id=t.department_id "
                "WHERE w.run_id='' AND w.work_date<%s ORDER BY w.team_id,w.work_date", (anc,))
    fwd, out = [anc + timedelta(days=i) for i in range(7)], []
    with db.tx() as conn:
        conn.execute("DELETE FROM demand_forecasts WHERE run_id=%s", (a.run_id,))
        for tid in dict.fromkeys(r["team_id"] for r in rows):
            h = [r for r in rows if r["team_id"] == tid]
            b = bias.get(f"demand_bias:{h[0]['dept']}", 1.0)
            f = forecast([r["d"] for r in h], [r["work_date"].weekday() for r in h], [d.weekday() for d in fwd], b)
            conn.cursor().executemany("INSERT INTO demand_forecasts(run_id,team_id,work_date,demand,low,high,method,wape) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                                      [(a.run_id, tid, d, x, lo, hi, f["method"], f["wape"]) for d, x, lo, hi in zip(fwd, f["demand"], f["low"], f["high"])])
            out.append({"team_id": tid, "team": h[0]["name"], **f, "bias": b, "last_week": round(sum(r["d"] for r in h[-7:]), 1), "record_ids": [r["id"] for r in h[-14:]]})
    c = context.load(a.run_id)
    with db.tx() as conn:
        conn.execute("DELETE FROM staffing_requirements WHERE run_id=%s", (a.run_id,))
        conn.cursor().executemany("INSERT INTO staffing_requirements(shift_id,required_staff,basis,run_id) VALUES (%s,%s,'Forecast demand plus a share of the backlog',%s)",
                                  [(s["id"], round(s["need"], 2), a.run_id) for s in c["slots"].values()])
    m = opt.evaluate(c, [], list(c["teams"]))
    demand = c["demand"]
    scen = {}
    for name, f in (("Demand 15% lower", .85), ("Expected demand", 1.0), ("Demand 15% higher", 1.15)):
        cc = context.set_need({**c, "slots": {i: dict(s) for i, s in c["slots"].items()}}, {t: [x * f for x in d] for t, d in demand.items()})
        x = opt.evaluate(cc, [], list(c["teams"]))
        scen[name] = {"coverage": x["coverage_overall"], "overtime_hours": x["overtime_hours"], "end_backlog": x["end_backlog"]}
    for o in out:
        sl = [s for s in c["slots"].values() if s["team"] == o["team_id"]]
        o.update(needed_shifts=round(sum(s["need"] for s in sl), 1), rostered_shifts=sum(len(s["assigned"]) for s in sl), coverage=m["per_team"][str(o["team_id"])]["coverage"],
                 expected_overtime=m["per_team"][str(o["team_id"])]["overtime_hours"], total=round(sum(o["demand"]), 1), total_low=round(sum(o["low"]), 1), total_high=round(sum(o["high"]), 1))
        o["gap_shifts"] = round(sum(max(0, s["need"] - len(s["assigned"])) for s in sl), 1)
    return {"teams": out, "scenarios": scen, "week_start": anc.isoformat(), "history_days": len({r["work_date"] for r in rows})}, f"7-day forecast for {len(out)} teams from {len(rows)} daily records", len(rows)


def plan_hash(rows: list[dict]) -> str:
    """Fingerprint of exactly what a manager approves."""
    key = [(r["action"], r["employee_id"], str(r["work_date"]) if r["work_date"] else None, r["from_shift_id"], r["to_shift_id"], r["task_id"]) for r in sorted(rows, key=lambda r: r["seq"])]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def plan_rows(plan_id: str, conn=None) -> list[dict]:
    return db.q("SELECT * FROM plan_assignments WHERE plan_id=%s ORDER BY seq", (plan_id,), conn)


def as_actions(rows: list[dict], anchor) -> list[dict]:
    return [{**r, "day": (r["work_date"] - anchor).days if r["work_date"] else None} for r in rows]


@tool("generate_workforce_plans", PlansIn)
def generate_workforce_plans(a: PlansIn):
    c = context.load(a.run_id)
    codes = {e["code"] for e in c["emps"].values()}
    if bad := set(a.limits.exclude_employees) - codes:
        raise ToolError(f"Unknown employee code: {sorted(bad)[0]}")
    anc, base = context.anchor(), opt.evaluate(c, [], a.target_team_ids)
    special = specialist_tasks(a.target_team_ids)
    out = []
    for kind in a.kinds:
        r = opt.solve(c, kind, a.target_team_ids, set(a.enforce.get(kind, [])), a.limits.model_dump())
        tasks, left = opt.match_tasks(c, special, r["actions"])
        acts = r["actions"] + tasks
        m = opt.evaluate(c, acts, a.target_team_ids)
        m["specialist_tasks_unmatched"] = len(left)
        sc = opt.score(m, base, c["rules"])
        m["score_parts"] = sc["parts"]
        pid = f"PLN-{uuid.uuid4().hex[:8].upper()}"
        rows = [{"seq": i + 1, "work_date": anc + timedelta(days=x["day"]) if x["day"] is not None else None, **x} for i, x in enumerate(acts)]
        with db.tx() as conn:
            conn.execute("UPDATE workforce_plans SET status='superseded', recommended=false WHERE run_id=%s AND kind=%s AND status IN ('proposed','valid')", (a.run_id, kind))
            v = conn.execute("SELECT COALESCE(max(version),0)+1 v FROM workforce_plans WHERE run_id=%s AND kind=%s", (a.run_id, kind)).fetchone()["v"]
            conn.execute("INSERT INTO workforce_plans(id,run_id,kind,name,version,status,metrics,assumptions,score,content_hash) VALUES (%s,%s,%s,%s,%s,'proposed',%s,%s,%s,%s)",
                         (pid, a.run_id, kind, opt.KINDS[kind], v, db.J(m), db.J(_assumptions(c, a.limits)), sc["total"], plan_hash(rows)))
            conn.cursor().executemany("INSERT INTO plan_assignments(plan_id,seq,action,employee_id,work_date,from_shift_id,to_shift_id,task_id,reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                                      [(pid, x["seq"], x["action"], x["employee_id"], x["work_date"], x["from_shift_id"], x["to_shift_id"], x["task_id"], x["reason"]) for x in rows])
        out.append({"plan_id": pid, "kind": kind, "name": opt.KINDS[kind], "version": v, "score": sc["total"], "actions": len(acts), "options_considered": r.get("variables", 0),
                    "metrics": {k: x for k, x in m.items() if k != "per_team"}, "note": r["note"]})
    return {"plans": out, "baseline": {k: v for k, v in base.items()}}, f"{len(out)} plan(s) calculated from {sum(p['options_considered'] for p in out)} candidate changes", len(c["slots"]) + len(c["emps"])


def _assumptions(c, limits: Limits) -> list[str]:
    A = c["assume"]
    out = [f"{A['productive_share']:.0%} of a paid hour is productive work", f"A qualified person covering another team delivers {A['cross_team_effectiveness']:.0%} of usual output",
           f"The existing backlog is cleared over {A['backlog_clear_days']:.0f} days", f"Overtime and extra shifts cost {c['rules']['overtime_multiplier']:.2f} times the hourly rate (demo figure)",
           "Demand follows the forecast; no new absences"]
    if limits.max_changes is not None:
        out.append(f"Manager limit: at most {limits.max_changes} changes")
    if limits.max_extra_cost is not None:
        out.append(f"Manager limit: extra shifts cost at most {limits.max_extra_cost:,.0f} AED")
    if not limits.allow_extra_shifts:
        out.append("Manager limit: no extra shifts")
    if limits.exclude_employees:
        out.append(f"Manager limit: no changes for {', '.join(limits.exclude_employees)}")
    return out


@tool("validate_workforce_plan", PlanIn)
def validate_workforce_plan(a: PlanIn):
    p = db.one("SELECT * FROM workforce_plans WHERE id=%s", (a.plan_id,))
    if not p:
        raise ToolError("Plan not found")
    c, rows = context.load(p["run_id"]), plan_rows(a.plan_id)
    acts = as_actions(rows, context.anchor())
    targets = db.one("SELECT array_agg(DISTINCT s.team_id) t FROM plan_assignments a JOIN shifts s ON s.id=a.to_shift_id WHERE plan_id=%s", (a.plan_id,))["t"] or list(c["teams"])
    tasks = {t["id"]: t for t in open_tasks()}
    r = validate(c, acts, tasks, opt.evaluate(c, [], targets), opt.evaluate(c, acts, targets))
    if not rows:
        r["passed"], r["required_changes"] = False, ["The plan contains no changes"]
        r["blocking"].append("empty")
    with db.tx() as conn:
        conn.execute("INSERT INTO risk_assessments(plan_id,run_id,passed,checks,required_changes) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (plan_id) DO UPDATE SET passed=EXCLUDED.passed,checks=EXCLUDED.checks,required_changes=EXCLUDED.required_changes",
                     (a.plan_id, p["run_id"], r["passed"], db.J(r["checks"]), db.J(r["required_changes"])))
        conn.execute("UPDATE workforce_plans SET status=%s WHERE id=%s AND status IN ('proposed','valid','rejected_by_risk')", ("valid" if r["passed"] else "rejected_by_risk", a.plan_id))
    return {"plan_id": a.plan_id, "kind": p["kind"], "name": p["name"], "version": p["version"], **r}, \
        f"{p['name']} v{p['version']}: " + ("passed" if r["passed"] else f"rejected, {len(r['required_changes'])} rule(s) broken"), len(rows)


# ---------------------------------------------------------------- approval
@tool("create_approval_request", ApprovalIn)
def create_approval_request(a: ApprovalIn):
    with db.tx() as conn:
        p = conn.execute("SELECT status FROM workforce_plans WHERE id=%s AND run_id=%s", (a.recommended_plan_id, a.run_id)).fetchone()
        if not p or p["status"] != "valid":
            raise ToolError("Only a plan that passed the risk checks can be sent for approval")
        open_ = conn.execute("SELECT id FROM approval_requests WHERE run_id=%s AND status='pending'", (a.run_id,)).fetchone()
        if open_:
            return {"request_id": open_["id"]}, "The pending approval request was reused", 1
        n = conn.execute("SELECT COALESCE(max(round),0)+1 n FROM approval_requests WHERE run_id=%s", (a.run_id,)).fetchone()["n"]
        rid = f"APR-{uuid.uuid4().hex[:8].upper()}"
        conn.execute("INSERT INTO approval_requests(id,run_id,round,recommended_plan_id,brief) VALUES (%s,%s,%s,%s,%s)", (rid, a.run_id, n, a.recommended_plan_id, db.J(a.brief)))
        conn.execute("UPDATE workforce_plans SET recommended=(id=%s) WHERE run_id=%s", (a.recommended_plan_id, a.run_id))
        graph().write([(f"approval:{rid}", "Approval", {"name": f"Approval request {n}", "status": "pending"})],
                      [(f"plan:{r['id']}", "PLAN_REQUIRES_APPROVAL", f"approval:{rid}") for r in conn.execute("SELECT id FROM workforce_plans WHERE run_id=%s AND status='valid'", (a.run_id,)).fetchall()], conn)
    graph().sync()
    return {"request_id": rid, "round": n}, "Approval request created; waiting for a manager", 1


@tool("record_manager_decision", DecisionIn)
def record_manager_decision(a: DecisionIn):
    with db.tx() as conn:
        r = conn.execute("SELECT * FROM approval_requests WHERE id=%s FOR UPDATE", (a.request_id,)).fetchone()
        if not r:
            raise ToolError("Approval request not found")
        if r["status"] != "pending":
            raise ToolError(f"This request was already decided ({r['status'].replace('_', ' ')})")
        h = None
        if a.decision == "approve":
            p = conn.execute("SELECT * FROM workforce_plans WHERE id=%s AND run_id=%s", (a.plan_id, r["run_id"])).fetchone()
            if not p or p["status"] != "valid":
                raise ToolError("Only a plan that passed the risk checks can be approved")
            h = p["content_hash"]
            conn.execute("UPDATE workforce_plans SET status='approved' WHERE id=%s", (a.plan_id,))
            conn.execute("UPDATE workforce_plans SET status='declined' WHERE run_id=%s AND status='valid'", (r["run_id"],))
        if a.decision == "reject":
            conn.execute("UPDATE workforce_plans SET status='declined' WHERE run_id=%s AND status='valid'", (r["run_id"],))
        if a.decision == "modify" and a.limits == Limits():
            raise ToolError("Choose at least one change to the limits before asking for a new plan")
        did = f"DEC-{uuid.uuid4().hex[:8].upper()}"
        conn.execute("INSERT INTO approval_decisions(id,request_id,plan_id,decision,decided_by,decided_role,note,constraints,plan_hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                     (did, a.request_id, a.plan_id if a.decision == "approve" else None, a.decision, a.decided_by, a.role, a.note, db.J(a.limits.model_dump()), h))
        status = {"approve": "approved", "reject": "rejected", "modify": "modification_requested"}[a.decision]
        conn.execute("UPDATE approval_requests SET status=%s WHERE id=%s", (status, a.request_id))
        db.audit(a.decided_by, f"approval.{a.decision}", a.request_id, {"plan_id": a.plan_id, "role": a.role, "note": a.note}, conn)
        graph().write([(f"approval:{a.request_id}", "Approval", {"status": status, "decision_id": did, "decided_role": a.role})], [], conn)
    graph().sync()
    return {"decision_id": did, "run_id": r["run_id"], "decision": a.decision}, f"Decision recorded: {status.replace('_', ' ')}", 1


# ---------------------------------------------------------------- execution
def _apply(conn, r: dict) -> tuple[bool, dict, dict, str]:
    """Apply one change if, and only if, the record is still in the state the manager saw."""
    if r["action"] == "assign_task":
        before = conn.execute("SELECT assignee_id,status FROM tasks WHERE id=%s FOR UPDATE", (r["task_id"],)).fetchone()
        after = {"assignee_id": r["employee_id"], "status": "in_progress"}
        if before == after:
            return True, before, after, "Already in place"
        n = conn.execute("UPDATE tasks SET assignee_id=%s,status='in_progress',plan_id=%s WHERE id=%s AND assignee_id IS NULL", (r["employee_id"], r["plan_id"], r["task_id"])).rowcount
        return n == 1, before, after, "Task assigned" if n else "Task already belongs to someone else"
    before = conn.execute("SELECT shift_id FROM shift_assignments WHERE employee_id=%s AND work_date=%s FOR UPDATE", (r["employee_id"], r["work_date"])).fetchone() or {"shift_id": None}
    after = {"shift_id": r["to_shift_id"]}
    if before == after:
        return True, before, after, "Already in place"
    if before["shift_id"] != r["from_shift_id"]:
        return False, before, after, "The roster changed after approval, so this change was not applied"
    if r["from_shift_id"] is None:
        conn.execute("INSERT INTO shift_assignments(employee_id,work_date,shift_id,source,is_extra,plan_id) VALUES (%s,%s,%s,'plan',true,%s)", (r["employee_id"], r["work_date"], r["to_shift_id"], r["plan_id"]))
    else:
        conn.execute("UPDATE shift_assignments SET shift_id=%s,source='plan',plan_id=%s,updated_at=now() WHERE employee_id=%s AND work_date=%s", (r["to_shift_id"], r["plan_id"], r["employee_id"], r["work_date"]))
    return True, before, after, "Extra shift added" if r["from_shift_id"] is None else "Shift updated"


@tool("execute_approved_plan", ExecIn)
def execute_approved_plan(a: ExecIn):
    """Re-checks the approval in the database, then applies each change at most once."""
    with db.tx() as conn:
        d = conn.execute("SELECT d.*,r.run_id,r.status req_status FROM approval_decisions d JOIN approval_requests r ON r.id=d.request_id WHERE d.id=%s FOR UPDATE", (a.decision_id,)).fetchone()
        if not d or d["run_id"] != a.run_id or d["decision"] != "approve" or d["req_status"] != "approved":
            raise ToolError("Execution refused: no valid manager approval exists for this run")
        p = conn.execute("SELECT * FROM workforce_plans WHERE id=%s FOR UPDATE", (d["plan_id"],)).fetchone()
        rows = plan_rows(p["id"], conn)
        if p["status"] not in ("approved", "executed") or plan_hash(rows) != d["plan_hash"]:
            raise ToolError("Execution refused: the plan is not the one the manager approved")
        if not conn.execute("SELECT 1 FROM risk_assessments WHERE plan_id=%s AND passed", (p["id"],)).fetchone():
            raise ToolError("Execution refused: the plan has not passed the risk checks")
        drill = conn.execute("SELECT fault_drill FROM workflow_runs WHERE id=%s", (a.run_id,)).fetchone()["fault_drill"]
        attempt = conn.execute("SELECT COALESCE(max(attempt),0)+1 n FROM execution_records WHERE plan_id=%s", (p["id"],)).fetchone()["n"]
        last = conn.execute("SELECT mismatches,passed FROM verification_records WHERE plan_id=%s ORDER BY attempt DESC LIMIT 1", (p["id"],)).fetchone()
        done = {r["plan_assignment_id"] for r in conn.execute("SELECT plan_assignment_id FROM execution_records WHERE plan_id=%s AND status='applied'", (p["id"],))}
        redo = {m["plan_assignment_id"] for m in last["mismatches"]} if last and not last["passed"] else set()
        todo = [r for r in rows if r["id"] not in done or r["id"] in redo]
        applied = failed = 0
        for i, r in enumerate(todo):
            if drill and attempt == 1 and i == 0:
                # Fault drill (chosen by the user): lose this write but log success, as a flaky system would.
                ok, before, after, msg = True, {"shift_id": r["from_shift_id"]}, {"shift_id": r["to_shift_id"]}, "Reported as applied (fault drill)"
            else:
                ok, before, after, msg = _apply(conn, r)
            applied, failed = applied + ok, failed + (not ok)
            conn.execute("INSERT INTO execution_records(run_id,plan_id,plan_assignment_id,decision_id,attempt,status,before_state,after_state,message) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                         "ON CONFLICT (plan_assignment_id) DO UPDATE SET attempt=EXCLUDED.attempt,status=EXCLUDED.status,before_state=EXCLUDED.before_state,after_state=EXCLUDED.after_state,message=EXCLUDED.message,executed_at=clock_timestamp()",
                         (a.run_id, p["id"], r["id"], a.decision_id, attempt, "applied" if ok else "failed", db.J(before), db.J(after), msg))
        conn.execute("UPDATE workforce_plans SET status='executed' WHERE id=%s", (p["id"],))
        db.audit("Workforce Execution", "plan.executed", p["id"], {"attempt": attempt, "applied": applied, "failed": failed, "skipped": len(rows) - len(todo), "decision": a.decision_id}, conn)
    return {"plan_id": p["id"], "attempt": attempt, "applied": applied, "failed": failed, "already_done": len(rows) - len(todo), "total": len(rows)}, \
        f"{applied} change(s) reported applied, {failed} failed, {len(rows) - len(todo)} already done", len(rows)


@tool("verify_workforce_changes", PlanIn)
def verify_workforce_changes(a: PlanIn):
    """Reads the roster again on its own connection and never consults the execution log."""
    p = db.one("SELECT * FROM workforce_plans WHERE id=%s", (a.plan_id,))
    if not p or p["status"] != "executed":
        raise ToolError("There is no executed plan to verify")
    rows, bad = plan_rows(a.plan_id), []
    with db.tx() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        roster = {(r["employee_id"], r["work_date"]): r["shift_id"] for r in db.q("SELECT employee_id,work_date,shift_id FROM shift_assignments WHERE work_date>=%s", (context.anchor(conn),), conn)}
        owner = {r["id"]: r["assignee_id"] for r in db.q("SELECT id,assignee_id FROM tasks WHERE status<>'done'", conn=conn)}
        codes = {r["id"]: r["code"] for r in db.q("SELECT id,code FROM employees", conn=conn)}
        tagged = db.one("SELECT count(*) n FROM shift_assignments WHERE plan_id=%s", (a.plan_id,), conn)["n"]
        c = context.load(p["run_id"], conn)
    for r in rows:
        found, want = (owner.get(r["task_id"]), r["employee_id"]) if r["action"] == "assign_task" else (roster.get((r["employee_id"], r["work_date"])), r["to_shift_id"])
        if found != want:
            bad.append({"plan_assignment_id": r["id"], "employee": codes[r["employee_id"]], "action": r["action"], "date": str(r["work_date"]) if r["work_date"] else None, "expected": want, "found": found})
    targets = sorted({c["slots"][r["to_shift_id"]]["team"] for r in rows if r["to_shift_id"]})
    now, plan = opt.evaluate(c, [], targets), p["metrics"]
    keys = ("coverage_affected", "coverage_overall", "overtime_hours", "end_backlog", "balance_index")
    recalc = {k: {"planned": plan[k], "found": now[k]} for k in keys}
    drift = [k for k in keys if abs(plan[k] - now[k]) > .6]
    unexpected = tagged - sum(r["action"] != "assign_task" for r in rows)
    ok = not bad and not drift and unexpected <= 0
    n = db.one("INSERT INTO verification_records(run_id,plan_id,attempt,passed,checked,mismatches,recalculated) SELECT %s,%s,COALESCE(max(attempt),0)+1,%s,%s,%s,%s FROM verification_records WHERE plan_id=%s RETURNING attempt",
               (p["run_id"], a.plan_id, ok, len(rows), db.J(bad), db.J(recalc), a.plan_id))["attempt"]
    return {"plan_id": a.plan_id, "attempt": n, "passed": ok, "checked": len(rows), "mismatches": bad, "recalculated": recalc, "metric_drift": drift, "record_ids": [r["id"] for r in rows]}, \
        f"{len(rows) - len(bad)} of {len(rows)} changes found in the live roster", len(roster) + len(owner)


# ---------------------------------------------------------------- learning
@tool("record_learning_outcome", PlanIn)
def record_learning_outcome(a: PlanIn):
    """Runs the simulated week, compares it with the prediction and with 'no change', and stores both."""
    p = db.one("SELECT * FROM workforce_plans WHERE id=%s", (a.plan_id,))
    v = db.one("SELECT passed FROM verification_records WHERE plan_id=%s ORDER BY attempt DESC LIMIT 1", (a.plan_id,))
    if not v or not v["passed"]:
        raise ToolError("An unverified plan cannot be learned from")
    run, anc = p["run_id"], context.anchor()
    c, acts = context.load(run), as_actions(plan_rows(a.plan_id), context.anchor())
    targets = sorted({c["slots"][x["to_shift_id"]]["team"] for x in acts if x["to_shift_id"]})
    st = db.one("SELECT crisis_injected, mode FROM demo_state")
    days = [anc + timedelta(days=i) for i in range(7)]
    if st["mode"] == "uploaded":
        last = context.load()["demand"]                      # last week's real demand, not the forecast
        actual = {t: world.continued_demand(d, t, run) for t, d in last.items()}
    else:
        actual = {t[0]: world.actual_demand(t, days, st["crisis_injected"], run) for t in world.TEAMS}
    missed = [m for m in world.actual_absences(list(c["emps"]), run) if m[1] in c["emps"][m[0]]["days"]]
    fc = {t: list(d) for t, d in c["demand"].items()}
    old = context.undo(c, acts)
    cc = context.set_need({**c, "slots": {i: dict(s) for i, s in c["slots"].items()}}, actual)
    oc = context.set_need({**old, "slots": {i: dict(s) for i, s in old["slots"].items()}}, actual)
    daily: dict = {}
    meas, none = opt.evaluate(cc, [], targets, missed=missed, daily=daily), opt.evaluate(oc, [], targets, missed=missed)
    err = {t: sum(abs(x - y) for x, y in zip(fc[t], actual[t])) for t in fc}
    tot = {t: sum(actual[t]) for t in fc}
    wape = 100 * sum(err[t] for t in targets) / sum(tot[t] for t in targets)
    keys = ("coverage_affected", "overtime_hours", "end_backlog", "balance_index", "overtime_cost")
    pred = {k: p["metrics"][k] for k in keys} | {"demand_hours": round(sum(sum(fc[t]) for t in targets), 1)}
    measured = {k: meas[k] for k in keys} | {"demand_hours": round(sum(tot[t] for t in targets), 1)}
    nochange = {k: none[k] for k in keys}
    ot_miss = abs(pred["overtime_hours"] - measured["overtime_hours"])
    material = wape > 20 or abs(pred["coverage_affected"] - measured["coverage_affected"]) > 10 or ot_miss > max(40, .4 * pred["overtime_hours"])
    success = measured["coverage_affected"] > nochange["coverage_affected"] and measured["overtime_hours"] + measured["end_backlog"] < nochange["overtime_hours"] + nochange["end_backlog"]
    changes = []
    with db.tx() as conn:
        if conn.execute("SELECT 1 FROM learning_outcomes WHERE run_id=%s", (run,)).fetchone():
            raise ToolError("The outcome of this run is already recorded")
        A = context.assumptions(conn)
        for dep in dict.fromkeys(c["teams"][t]["dept_code"] for t in targets):
            ts = [t for t in fc if c["teams"][t]["dept_code"] == dep]
            ratio = sum(tot[t] for t in ts) / max(1e-9, sum(sum(fc[t]) for t in ts))
            cur = A[f"demand_bias:{dep}"]
            new = round(max(.8, min(1.25, cur * (1 + .5 * (ratio - 1)))), 3)
            if abs(new - cur) >= .005:
                conn.execute("UPDATE planning_assumptions SET value=%s,version=version+1,updated_by=%s,updated_at=now() WHERE key=%s", (new, run, f"demand_bias:{dep}"))
                changes.append({"key": f"demand_bias:{dep}", "department": next(x["dept"] for x in c["teams"].values() if x["dept_code"] == dep), "from": cur, "to": new, "why": f"Measured demand was {100 * ratio:.0f}% of the forecast; half of the difference is carried forward"})
                db.audit("Learning and Feedback", "assumption.updated", f"demand_bias:{dep}", {"from": cur, "to": new, "run": run}, conn)
        lessons = [f"The demand forecast for the affected teams was off by {wape:.1f}% on average.",
                   f"Coverage in the affected teams was {measured['coverage_affected']}% against {pred['coverage_affected']}% predicted, and {nochange['coverage_affected']}% if nothing had changed.",
                   f"Overtime was {measured['overtime_hours']} hours, against {pred['overtime_hours']} hours predicted, and {nochange['overtime_hours']} hours if nothing had changed."]
        lessons.append("The intervention worked in the simulation." if success else "The intervention did not clearly beat doing nothing in the simulation.")
        ids = []
        for t in fc:
            for day, x in zip(days, daily[t]):
                r = conn.execute("INSERT INTO workload_records(team_id,work_date,demand_hours,capacity_hours,completed_hours,backlog_hours,overtime_hours,source,run_id) VALUES (%s,%s,%s,%s,%s,%s,%s,'simulated_outcome',%s) RETURNING id",
                                 (t, day, *(round(x[k], 2) for k in ("demand", "capacity", "completed", "backlog", "overtime")), run)).fetchone()
                if t in targets:
                    ids.append(r["id"])
        e = {"demand_wape_pct": round(wape, 1), "coverage_points": round(measured["coverage_affected"] - pred["coverage_affected"], 1), "overtime_hours": round(measured["overtime_hours"] - pred["overtime_hours"], 1),
             "end_backlog": round(measured["end_backlog"] - pred["end_backlog"], 1), "unexpected_absences": len(missed)}
        conn.execute("INSERT INTO learning_outcomes(run_id,plan_id,predicted,measured,no_change,errors,success,material_difference,lessons,assumption_changes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                     (run, a.plan_id, db.J(pred), db.J(measured), db.J(nochange), db.J(e), success, material, db.J(lessons), db.J(changes)))
    return {"predicted": pred, "measured": measured, "no_change": nochange, "errors": e, "success": success, "material_difference": material, "lessons": lessons,
            "assumption_changes": changes, "record_ids": ids, "target_team_ids": targets}, "Simulated week measured and compared with the prediction", len(ids)
