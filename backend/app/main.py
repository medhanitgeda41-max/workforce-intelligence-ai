"""HTTP API. Read endpoints need a signed-in user; anything that changes data needs a manager."""
import base64
import binascii
import logging
import threading
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import TYPE_CHECKING, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import attendance, auth, context, db, imports, llm, seed, tools
from .auth import User, current, need, throttle
from .config import settings
from .engine import optimizer as opt
from .graph_store import graph
from .schemas import Conflict

if TYPE_CHECKING:
    from .workflow import Runner

logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("neo4j").setLevel("ERROR")
log = logging.getLogger("wfi.api")
runner: "Runner | None" = None
_loading = threading.Lock()


def engine() -> "Runner":
    """The agent workflow. Its libraries are slow to load, so the site opens first and they follow."""
    global runner
    with _loading:
        if runner is None:
            from .workflow import Runner
            r = Runner()
            r.recover()
            runner = r
    return runner


def warm_up(stop: threading.Event):
    if stop.wait(12):                            # let the first page load on a small server
        return
    try:
        engine()
        import scipy.optimize, scipy.sparse       # noqa: E401,F401  the planner needs them in the first run
        graph().sync()
    except Exception:
        log.exception("warm-up failed; the workflow will load when it is first used")


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings().check()
    db.migrate()
    if not db.one("SELECT 1 FROM demo_state"):
        seed.reset("system:first-start")
    stop = threading.Event()
    threading.Thread(target=warm_up, args=(stop,), name="warm-up", daemon=True).start()
    yield
    stop.set()
    db.close()


app = FastAPI(title="Workforce Intelligence AI", version="1.0.0", lifespan=lifespan,
              description="Decision support for workforce planning. All data is synthetic and belongs to a fictional organisation.")


@app.middleware("http")
async def crash(request: Request, call_next):
    """Turn unexpected errors into JSON here, inside the CORS layer, so browsers can read them."""
    try:
        return await call_next(request)
    except Exception:
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"detail": "Something went wrong on the server. Try again."}, 500)


app.add_middleware(CORSMiddleware, allow_origins=settings().origins, allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type"])


@app.exception_handler(Conflict)
@app.exception_handler(seed.Busy)
async def conflict(_: Request, e: Exception):
    return JSONResponse({"detail": str(e)}, 409)


def agent_list() -> dict:
    from .agents import AGENTS
    return AGENTS


# ---------------------------------------------------------------- health and sign-in
@app.get("/", tags=["health"])
def root():
    return {"service": "Workforce Intelligence AI", "docs": "/docs", "health": "/health", "ready": "/health/ready"}


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
def ready():
    try:
        n = db.one("SELECT count(*) n FROM employees")["n"]
        pg = {"connected": True, "employees": n}
        kg = graph().status()
    except Exception as e:
        return JSONResponse({"status": "unavailable", "postgresql": {"connected": False, "error": type(e).__name__}}, 503)
    return {"status": "ok" if kg["connected"] else "degraded", "postgresql": pg, "evidence_graph": kg, "reasoning": llm.mode(), "data": (db.one("SELECT mode m FROM demo_state") or {"m": "demo"})["m"].replace("demo", "synthetic")}


class SignIn(BaseModel):
    role: Literal["viewer", "manager", "admin"]
    code: str = Field("", max_length=200)


@app.get("/auth/options", tags=["sign-in"])
def auth_options():
    s = settings()
    return {"demo": s.demo_login_enabled, "needs_code": bool(s.judge_access_code), "admin": bool(s.admin_access_code)}


@app.post("/auth/sign-in", tags=["sign-in"], dependencies=[Depends(throttle("login", 20, 60))])
def sign_in(b: SignIn):
    r = auth.sign_in(b.role, b.code)
    db.audit(f"{r['role']}:{r['name']}", "auth.sign_in")
    return r


# ---------------------------------------------------------------- dashboard reads
def snapshot():
    c = context.load()
    return c, opt.evaluate(c, [], list(c["teams"]))


@app.get("/overview", tags=["dashboard"])
def overview(_: User = Depends(current)):
    c, m = snapshot()
    a = context.anchor()
    st = db.one("SELECT * FROM demo_state")
    tasks = db.one("SELECT count(*) FILTER (WHERE status<>'done') open, count(*) FILTER (WHERE status<>'done' AND assignee_id IS NULL) unassigned, count(*) FILTER (WHERE status<>'done' AND due_on<%s) overdue FROM tasks", (a,))
    trend = db.q("SELECT work_date date, sum(demand_hours)::float demand, sum(capacity_hours)::float capacity, sum(overtime_hours)::float overtime, sum(backlog_hours)::float backlog FROM workload_records WHERE run_id='' AND work_date>=%s GROUP BY 1 ORDER BY 1", (a - timedelta(days=28),))
    depts: dict = {}
    for v in m["per_team"].values():
        depts.setdefault(v["department"], []).append(v)
    covered = sum(1 for t in c["teams"] if any(tools.skill_match(e["skills"], c["team_req"][t])["qualified"] for e in c["emps"].values() if e["team"] != t))
    holders = db.q("SELECT s.name, count(*) FILTER (WHERE es.certified) certified FROM skills s LEFT JOIN employee_skills es ON es.skill_id=s.id WHERE s.specialist GROUP BY 1 ORDER BY 2,1")
    last = db.one("SELECT id,status,headline,created_at FROM workflow_runs ORDER BY created_at DESC LIMIT 1")
    away = sum(1 for e in c["emps"].values() if e["absent"])
    return {"organisation": st["org_name"], "week_start": a, "crisis_active": st["crisis_injected"], "employees": len(c["emps"]), "available": len(c["emps"]) - away, "away": away,
            "coverage": m["coverage_overall"], "projected_overtime": m["overtime_hours"], "balance_index": m["balance_index"], "tasks": tasks, "trend": trend,
            "departments": [{"name": k, "coverage": round(sum(x["coverage"] * x["demand"] for x in v) / max(1, sum(x["demand"] for x in v)), 1), "utilisation": round(sum(x["utilisation"] for x in v) / len(v), 1),
                             "overtime": round(sum(x["overtime_hours"] for x in v), 1), "teams": v} for k, v in depts.items()],
            "skills_coverage": round(100 * covered / len(c["teams"])), "scarcest_skills": holders[:4],
            "alerts": db.q("SELECT id,kind,severity,message,evidence_ids,run_id,created_at FROM workforce_alerts WHERE status='open' ORDER BY id DESC LIMIT 10"),
            "pending_approvals": db.one("SELECT count(*) n FROM approval_requests WHERE status='pending'")["n"], "last_run": last, "reasoning": llm.mode()}


@app.get("/workforce", tags=["dashboard"])
def workforce(u: User = Depends(current)):
    c = context.load()
    rows = db.q("SELECT e.id,e.code,e.display_name name,e.job_role role,e.experience_years experience,t.name team,d.name department FROM employees e JOIN teams t ON t.id=e.team_id JOIN departments d ON d.id=t.department_id ORDER BY e.id")
    out = []
    for r in rows:
        e = c["emps"][r["id"]]
        if u.role == "viewer":
            r.pop("name")                       # viewers only ever see anonymous codes
        out.append({**r, "scheduled_hours": e["hours"], "avg_week_hours": e["avg_hours"], "high_load": e["avg_hours"] >= c["rules"]["high_load_hours"], "away": bool(e["absent"]), "open_to_extra": e["extra_ok"], "skills": len(e["skills"])})
    return {"employees": out, "high_load_hours": c["rules"]["high_load_hours"], "names_hidden": u.role == "viewer"}


@app.get("/shifts", tags=["dashboard"])
def shifts(_: User = Depends(current)):
    c = context.load()
    return {"week_start": c["anchor"], "teams": [{"id": k, "name": t["name"], "department": t["dept"]} for k, t in c["teams"].items()],
            "shifts": [{"id": s["id"], "team_id": s["team"], "day": s["day"], "date": s["date"], "type": s["type"], "needed": round(s["need"], 1), "assigned": len(s["assigned"]), "coverage": round(100 * min(1, len(s["assigned"]) / s["need"])) if s["need"] else 100} for s in c["slots"].values()]}


@app.get("/departments", tags=["dashboard"])
def departments(_: User = Depends(current)):
    c, m = snapshot()
    size, cost = {}, {}
    for e in c["emps"].values():
        size[e["team"]] = size.get(e["team"], 0) + 1
        cost[e["team"]] = cost.get(e["team"], 0) + e["hours"] * e["rate"]
    backlog = {r["team_id"]: r["n"] for r in db.q("SELECT team_id,count(*) n FROM tasks WHERE status<>'done' GROUP BY 1")}
    out: dict = {}
    for t, v in c["teams"].items():
        x = m["per_team"][str(t)]
        d = out.setdefault(v["dept"], {"name": v["dept"], "budget": c["budgets"][v["dept"]], "projected_cost": 0, "teams": []})
        d["projected_cost"] = round(d["projected_cost"] + cost[t] + x["overtime_cost"])
        d["teams"].append({"id": t, **{k: x[k] for k in ("team", "coverage", "utilisation", "overtime_hours", "end_backlog")}, "staff": size[t], "open_tasks": backlog.get(t, 0)})
    return list(out.values())


@app.get("/skills", tags=["dashboard"])
def skills(_: User = Depends(current)):
    s = db.q("SELECT s.id,s.name,s.specialist,count(es.employee_id) holders,count(*) FILTER (WHERE es.certified) certified,round(avg(es.level),1)::float avg_level,"
             "(SELECT count(*) FROM task_requirements r JOIN tasks t ON t.id=r.task_id WHERE r.skill_id=s.id AND t.status<>'done') open_tasks,"
             "(SELECT count(*) FROM task_requirements r JOIN tasks t ON t.id=r.task_id WHERE r.skill_id=s.id AND t.status<>'done' AND t.assignee_id IS NULL) unassigned FROM skills s LEFT JOIN employee_skills es ON es.skill_id=s.id GROUP BY s.id ORDER BY s.id")
    mx = db.q("SELECT d.name department,es.skill_id,count(*) n FROM employee_skills es JOIN employees e ON e.id=es.employee_id JOIN teams t ON t.id=e.team_id JOIN departments d ON d.id=t.department_id GROUP BY 1,2")
    return {"skills": s, "matrix": mx, "departments": [d["name"] for d in db.q("SELECT name FROM departments ORDER BY id")]}


@app.get("/workload", tags=["dashboard"])
def workload(_: User = Depends(current)):
    a = context.anchor()
    daily = db.q("SELECT t.name team,w.work_date date,w.demand_hours::float demand,w.capacity_hours::float capacity,w.backlog_hours::float backlog,w.overtime_hours::float overtime FROM workload_records w JOIN teams t ON t.id=w.team_id WHERE run_id='' AND work_date>=%s ORDER BY t.id,work_date", (a - timedelta(days=21),))
    p, _, _ = tools.get_productivity_metrics(tools.TeamsIn())
    return {"daily": daily, "productivity": p}


@app.get("/forecast", tags=["dashboard"])
def forecast(run_id: str | None = None, _: User = Depends(current)):
    r = db.one("SELECT run_id FROM demand_forecasts WHERE run_id=COALESCE(%s,run_id) ORDER BY id DESC LIMIT 1", (run_id,))
    if not r:
        return {"run_id": None, "teams": []}
    a, rid = context.anchor(), r["run_id"]
    fc = db.q("SELECT f.team_id,t.name team,f.work_date date,f.demand::float,f.low::float,f.high::float,f.method,f.wape::float FROM demand_forecasts f JOIN teams t ON t.id=f.team_id WHERE run_id=%s ORDER BY team_id,work_date", (rid,))
    hist = db.q("SELECT team_id,work_date date,demand_hours::float demand,run_id FROM workload_records WHERE (run_id='' AND work_date>=%s) OR run_id=%s ORDER BY work_date", (a - timedelta(days=21), rid))
    rep = db.one("SELECT output FROM agent_runs WHERE run_id=%s AND agent='Workforce Forecasting' AND status='completed' ORDER BY id DESC LIMIT 1", (rid,))
    d = rep["output"]["data"] if rep else {"teams": [], "scenarios": {}}
    extra = {t["team_id"]: t for t in d["teams"]}
    return {"run_id": rid, "scenarios": d["scenarios"], "teams": [
        {"team_id": t, "team": next(f["team"] for f in fc if f["team_id"] == t), "method": next(f["method"] for f in fc if f["team_id"] == t), "wape": next(f["wape"] for f in fc if f["team_id"] == t),
         "summary": {k: extra[t][k] for k in ("needed_shifts", "rostered_shifts", "coverage", "expected_overtime", "gap_shifts", "backtest")} if t in extra else None,
         "history": [{"date": h["date"], "demand": h["demand"]} for h in hist if h["team_id"] == t and not h["run_id"]], "measured": [{"date": h["date"], "demand": h["demand"]} for h in hist if h["team_id"] == t and h["run_id"]],
         "forecast": [{k: f[k] for k in ("date", "demand", "low", "high")} for f in fc if f["team_id"] == t]} for t in dict.fromkeys(f["team_id"] for f in fc)]}


# ---------------------------------------------------------------- runs, plans, evidence
@app.get("/runs", tags=["workflow"])
def runs(_: User = Depends(current)):
    return db.q("SELECT id,status,headline,error,fault_drill,reasoning_mode,created_at,updated_at FROM workflow_runs ORDER BY created_at DESC LIMIT 30")


class Start(BaseModel):
    fault_drill: bool = False


@app.post("/runs", tags=["workflow"], status_code=202, dependencies=[Depends(throttle("run", 20, 60))])
def start_run(b: Start, u: User = Depends(need("manager"))):
    return {"run_id": engine().start(u.actor, b.fault_drill)}


def plans_of(run_id: str, everything=False):
    rows = db.q("SELECT p.id,p.kind,p.name,p.version,p.status,p.metrics,p.assumptions,p.score::float score,p.recommended,r.passed,r.checks,r.required_changes FROM workforce_plans p LEFT JOIN risk_assessments r ON r.plan_id=p.id WHERE p.run_id=%s ORDER BY p.created_at", (run_id,))
    return rows if everything else [r for r in rows if r["status"] not in ("rejected_by_risk", "superseded")]


@app.get("/runs/{run_id}", tags=["workflow"])
def run_detail(run_id: str, _: User = Depends(current)):
    r = db.one("SELECT * FROM workflow_runs WHERE id=%s", (run_id,))
    if not r:
        raise HTTPException(404, "Run not found")
    return {**r, "transitions": db.q("SELECT status,note,at FROM run_transitions WHERE run_id=%s ORDER BY id", (run_id,)),
            "agents": db.q("SELECT a.*,(SELECT count(*) FROM evidence_records e WHERE e.run_id=a.run_id AND e.agent=a.agent AND e.created_at BETWEEN a.started_at AND COALESCE(a.finished_at,now())) evidence_count FROM agent_runs a WHERE run_id=%s ORDER BY id", (run_id,)),
            "tool_calls": db.q("SELECT id,agent_run_id,agent,tool,input,ok,rows_read,summary,error,duration_ms,at FROM tool_calls WHERE run_id=%s ORDER BY id", (run_id,)),
            "plans": plans_of(run_id, True), "approval": db.one("SELECT id,round,status,recommended_plan_id FROM approval_requests WHERE run_id=%s ORDER BY round DESC LIMIT 1", (run_id,)),
            "verification": db.q("SELECT attempt,passed,checked,mismatches,recalculated,created_at FROM verification_records WHERE run_id=%s ORDER BY id", (run_id,)),
            "learning": db.one("SELECT predicted,measured,no_change,errors,success,material_difference,lessons,assumption_changes FROM learning_outcomes WHERE run_id=%s", (run_id,))}


@app.post("/runs/{run_id}/resume", tags=["workflow"], status_code=202)
def resume(run_id: str, u: User = Depends(need("manager"))):
    engine().resume(run_id, u.actor)
    return {"run_id": run_id}


@app.get("/plans/{plan_id}", tags=["workflow"])
def plan(plan_id: str, u: User = Depends(current)):
    p = db.one("SELECT p.*,p.score::float score,r.passed,r.checks FROM workforce_plans p LEFT JOIN risk_assessments r ON r.plan_id=p.id WHERE p.id=%s", (plan_id,))
    if not p:
        raise HTTPException(404, "Plan not found")
    rows = db.q("SELECT a.seq,a.action,e.code employee,e.display_name name,a.work_date date,ft.name from_team,fs.shift_type from_shift,tt.name to_team,ts.shift_type to_shift,k.code task,k.title task_title,a.reason FROM plan_assignments a JOIN employees e ON e.id=a.employee_id "
                "LEFT JOIN shifts fs ON fs.id=a.from_shift_id LEFT JOIN teams ft ON ft.id=fs.team_id LEFT JOIN shifts ts ON ts.id=a.to_shift_id LEFT JOIN teams tt ON tt.id=ts.team_id LEFT JOIN tasks k ON k.id=a.task_id WHERE a.plan_id=%s ORDER BY a.seq", (plan_id,))
    if u.role == "viewer":
        for r in rows:
            r.pop("name")
    return {**p, "changes": rows}


@app.get("/approvals", tags=["approval"])
def approvals(_: User = Depends(current)):
    rows = db.q("SELECT r.id,r.run_id,r.round,r.status,r.recommended_plan_id,r.brief,r.created_at,d.decision,d.decided_role,d.note,d.created_at decided_at,d.constraints,d.plan_id decided_plan_id FROM approval_requests r LEFT JOIN approval_decisions d ON d.request_id=r.id ORDER BY r.created_at DESC LIMIT 20")
    for r in rows:
        r["plans"] = plans_of(r["run_id"]) if r["status"] in ("pending", "approved", "rejected") else []
    return rows


class Decide(BaseModel):
    decision: Literal["approve", "reject", "modify"]
    plan_id: str | None = None
    note: str = Field("", max_length=1000)
    limits: tools.Limits = Field(default_factory=tools.Limits)


@app.post("/approvals/{request_id}/decision", tags=["approval"], status_code=202)
def decide(request_id: str, b: Decide, u: User = Depends(need("manager"))):
    return engine().decide(request_id=request_id, decision=b.decision, plan_id=b.plan_id, note=b.note, limits=b.limits.model_dump(), decided_by=u.actor, role=u.role)


@app.get("/evidence", tags=["evidence"])
def evidence(run_id: str | None = None, _: User = Depends(current)):
    rid = run_id or (db.one("SELECT id FROM workflow_runs ORDER BY created_at DESC LIMIT 1") or {}).get("id")
    return {"run_id": rid, "evidence": db.q("SELECT * FROM evidence_records WHERE run_id=%s ORDER BY created_at", (rid,))}


SOURCES = {"workload_records": "SELECT w.id,t.name team,work_date,demand_hours,capacity_hours,backlog_hours,overtime_hours,source FROM workload_records w JOIN teams t ON t.id=w.team_id WHERE w.id=ANY(%s) ORDER BY w.id",
           "shifts": "SELECT s.id,t.name team,work_date,shift_type,(SELECT count(*) FROM shift_assignments a WHERE a.shift_id=s.id) rostered_now FROM shifts s JOIN teams t ON t.id=s.team_id WHERE s.id=ANY(%s) ORDER BY s.id",
           "overtime_records": "SELECT o.id,e.code employee,work_date,hours,source FROM overtime_records o JOIN employees e ON e.id=o.employee_id WHERE o.id=ANY(%s) ORDER BY o.id",
           "productivity_records": "SELECT p.id,t.name team,week_start,tasks_done,hours_worked,on_time_pct,avg_difficulty FROM productivity_records p JOIN teams t ON t.id=p.team_id WHERE p.id=ANY(%s) ORDER BY p.id",
           "absence_records": "SELECT a.id,e.code employee,start_date,end_date,source FROM absence_records a JOIN employees e ON e.id=a.employee_id WHERE a.id=ANY(%s) ORDER BY a.id",
           "tasks": "SELECT id,code,title,priority,difficulty,est_hours,status,due_on,source FROM tasks WHERE id=ANY(%s) ORDER BY id",
           "employees": "SELECT e.id,e.code,job_role,t.name team FROM employees e JOIN teams t ON t.id=e.team_id WHERE e.id=ANY(%s) ORDER BY e.id",
           "attendance_records": "SELECT r.id,e.code employee,s.work_date,r.status,r.time_in,r.time_out FROM attendance_records r JOIN employees e ON e.id=r.employee_id JOIN attendance_sheets s ON s.id=r.sheet_id WHERE r.id=ANY(%s) ORDER BY r.id",
           "plan_assignments": "SELECT p.id,e.code employee,action,work_date,from_shift_id,to_shift_id,task_id FROM plan_assignments p JOIN employees e ON e.id=p.employee_id WHERE p.id=ANY(%s) ORDER BY p.id"}


@app.get("/evidence/{evidence_id}", tags=["evidence"])
def evidence_detail(evidence_id: str, _: User = Depends(current)):
    e = db.one("SELECT * FROM evidence_records WHERE id=%s", (evidence_id,))
    if not e:
        raise HTTPException(404, "Evidence not found")
    return {**e, "source_records": db.q(SOURCES[e["source_table"]], (e["source_record_ids"][:50],)), "links": graph().neighbourhood([f"evidence:{evidence_id}"], 1, 60)}


@app.get("/graph", tags=["evidence"])
def graph_view(run_id: str | None = None, uid: str | None = Query(None, max_length=80), _: User = Depends(current)):
    """The reasoning chain of a run, or the direct neighbours of one node."""
    if uid:
        return {**graph().neighbourhood([uid], 1, 80), "run_id": run_id}
    rid = run_id or (db.one("SELECT id FROM workflow_runs WHERE EXISTS (SELECT 1 FROM evidence_records e WHERE e.run_id=workflow_runs.id) ORDER BY created_at DESC LIMIT 1") or {}).get("id")
    if not rid:
        return {"run_id": None, "backend": graph().status()["backend"], "nodes": [], "edges": []}
    g = graph()
    start = [f"evidence:{r['id']}" for r in db.q("SELECT id FROM evidence_records WHERE run_id=%s", (rid,))] + [f"plan:{r['id']}" for r in db.q("SELECT id FROM workforce_plans WHERE run_id=%s AND status<>'superseded'", (rid,))]
    start += [f"approval:{r['id']}" for r in db.q("SELECT id FROM approval_requests WHERE run_id=%s", (rid,))] + [f"outcome:{rid}"]
    start += [f"execution:{r['id']}" for r in db.q("SELECT id FROM workforce_plans WHERE run_id=%s AND status='executed'", (rid,))]
    return {**g.neighbourhood(start, 1, 600), "run_id": rid}


@app.get("/graph/status", tags=["evidence"])
def graph_status(_: User = Depends(current)):
    return graph().status()


@app.get("/executions", tags=["workflow"])
def executions(_: User = Depends(current)):
    return db.q("SELECT x.id,x.run_id,x.plan_id,p.name plan,x.attempt,x.status,x.before_state,x.after_state,x.message,x.executed_at,a.action,e.code employee,a.work_date date,ft.name||' '||fs.shift_type from_label,tt.name||' '||ts.shift_type to_label,k.code task "
                "FROM execution_records x JOIN workforce_plans p ON p.id=x.plan_id JOIN plan_assignments a ON a.id=x.plan_assignment_id JOIN employees e ON e.id=a.employee_id LEFT JOIN shifts fs ON fs.id=a.from_shift_id LEFT JOIN teams ft ON ft.id=fs.team_id "
                "LEFT JOIN shifts ts ON ts.id=a.to_shift_id LEFT JOIN teams tt ON tt.id=ts.team_id LEFT JOIN tasks k ON k.id=a.task_id ORDER BY x.executed_at DESC,a.seq LIMIT 400")


@app.get("/audit", tags=["governance"])
def audit(_: User = Depends(need("manager"))):
    return db.q("SELECT id,at,actor,action,target,detail FROM audit_logs ORDER BY id DESC LIMIT 100")


# ---------------------------------------------------------------- settings and demo
@app.get("/settings", tags=["governance"])
def get_settings(_: User = Depends(current)):
    return {"rules": db.q("SELECT key,label,value::float,unit,min_value::float,max_value::float FROM operating_rules ORDER BY key"),
            "assumptions": db.q("SELECT key,label,value::float,version,updated_by,updated_at FROM planning_assumptions ORDER BY key"),
            "graph": graph().status(), "reasoning": llm.mode(), "agents": [{"name": k, "responsibility": v, "tools": sorted(tools.ALLOWED[k])} for k, v in agent_list().items()]}


class RuleIn(BaseModel):
    value: float


@app.put("/settings/rules/{key}", tags=["governance"])
def set_rule(key: str, b: RuleIn, u: User = Depends(need("manager"))):
    with db.tx() as c:
        seed.lock_free(c)
        r = c.execute("SELECT value::float v,min_value::float lo,max_value::float hi FROM operating_rules WHERE key=%s FOR UPDATE", (key,)).fetchone()
        if not r:
            raise HTTPException(404, "Rule not found")
        if not r["lo"] <= b.value <= r["hi"]:
            raise HTTPException(422, f"Choose a value from {r['lo']:g} to {r['hi']:g}")
        c.execute("UPDATE operating_rules SET value=%s WHERE key=%s", (b.value, key))
        db.audit(u.actor, "rule.changed", key, {"from": r["v"], "to": b.value}, c)
    return {"key": key, "value": b.value}


@app.get("/demo", tags=["demo"])
def demo_state(_: User = Depends(current)):
    s = db.one("SELECT anchor_date,crisis_injected,seeded_at,mode,org_name,notes FROM demo_state")
    run = db.one("SELECT id,status,headline,error,fault_drill,created_at FROM workflow_runs ORDER BY created_at DESC LIMIT 1")
    return {**s, "run": run, "counts": {t: db.one(f"SELECT count(*) n FROM {t}")["n"] for t in ("employees", "teams", "departments", "tasks", "workload_records", "shift_assignments")}}


@app.post("/demo/reset", tags=["demo"], dependencies=[Depends(throttle("reset", 10, 60))])
def demo_reset(u: User = Depends(need("manager"))):
    return {"reset": True, "rows": seed.reset(u.actor)}


@app.post("/demo/crisis", tags=["demo"], dependencies=[Depends(throttle("reset", 10, 60))])
def demo_crisis(u: User = Depends(need("manager"))):
    return seed.inject_crisis(u.actor)


# ---------------------------------------------------------------- upload a company
class OneFile(BaseModel):
    name: str = Field(max_length=120)
    file: str = Field(max_length=5_600_000)


class Upload(BaseModel):
    file: str = Field("", max_length=5_600_000)             # base64, about 4 MB
    files: list[OneFile] = Field(default_factory=list, max_length=10)   # or several Excel and CSV files
    choices: dict[str, dict] = Field(default_factory=dict)    # a person's corrections, per sheet


class Load(Upload):
    organisation: str = Field(min_length=2, max_length=60)
    confirmed: bool                                           # "invented data, or I may use it here"


def decode(b: Upload) -> bytes | list[tuple[str, bytes]]:
    try:
        if b.files:
            return [(f.name, base64.b64decode(f.file, validate=True)) for f in b.files]
        return base64.b64decode(b.file, validate=True)
    except binascii.Error:
        raise HTTPException(422, "The file did not arrive in one piece. Try again.")


@app.exception_handler(attendance.BadPhoto)
@app.exception_handler(imports.BadFile)
async def bad_file(_: Request, e: Exception):
    return JSONResponse({"detail": str(e)}, 422)


@app.get("/company/{which}.xlsx", tags=["company"])
def company_file(which: Literal["template", "sample"], _: User = Depends(current)):
    data = imports.template() if which == "template" else imports.sample()
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f"attachment; filename=workforce-{which}.xlsx"})


@app.post("/company/preview", tags=["company"], dependencies=[Depends(throttle("preview", 40, 60))])
def company_preview(b: Upload, _: User = Depends(need("manager"))):
    """Recognise sheets, columns and names. Nothing is stored."""
    return imports.preview(decode(b), b.choices)


@app.post("/company/load", tags=["company"], dependencies=[Depends(throttle("reset", 10, 60))])
def company_load(b: Load, u: User = Depends(need("manager"))):
    if not b.confirmed:
        raise HTTPException(422, "Confirm that this data may be used in a shared demonstration")
    return imports.load(decode(b), b.choices, b.organisation.strip(), u.actor)


# ---------------------------------------------------------------- attendance photo
class Photo(BaseModel):
    image: str = Field(max_length=5_600_000)                # base64, about 4 MB
    team_id: int
    calendar_date: date


@app.get("/attendance", tags=["attendance"])
def attendance_list(u: User = Depends(current)):
    return {"teams": attendance.teams(), "sheets": attendance.recent(u.role == "viewer"), "can_read": bool(settings().llm_api_key and llm.vision_model())}


@app.post("/attendance/read", tags=["attendance"], dependencies=[Depends(throttle("photo", 6, 60))])
def attendance_read(b: Photo, _: User = Depends(need("manager"))):
    """Read a photo and compare its date and department. Nothing is stored."""
    return attendance.read(b.image, b.team_id, b.calendar_date)


@app.post("/attendance/save", tags=["attendance"], dependencies=[Depends(throttle("save", 20, 60))])
def attendance_save(b: attendance.Sheet, u: User = Depends(need("manager"))):
    return attendance.save(b, u.actor)
