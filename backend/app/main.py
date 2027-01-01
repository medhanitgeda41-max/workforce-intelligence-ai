"""HTTP API. Read endpoints need a signed-in user; anything that changes data needs a manager."""
import base64
import binascii
import logging
import threading
from contextlib import asynccontextmanager
from datetime import date
from typing import TYPE_CHECKING, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import attendance, auth, chat, context, dataset, db, forecasts, imports, llm, tools
from .auth import User, current, need, throttle
from .config import settings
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
    if db.one("SELECT 1 FROM demo_state WHERE mode='demo'"):
        dataset.clear("system:simulated-data-removed")       # older versions started with an invented company
    stop = threading.Event()
    threading.Thread(target=warm_up, args=(stop,), name="warm-up", daemon=True).start()
    yield
    stop.set()
    db.close()


app = FastAPI(title="Workforce Intelligence AI", version="1.0.0", lifespan=lifespan,
              description="Workforce forecasting and cost-optimised shift planning on a company's own uploaded data.")


@app.middleware("http")
async def crash(request: Request, call_next):
    """Turn unexpected errors into JSON here, inside the CORS layer, so browsers can read them."""
    try:
        return await call_next(request)
    except Exception:
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"detail": "Something went wrong on the server. Try again."}, 500)


app.add_middleware(CORSMiddleware, allow_origins=settings().origins, allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type"])


@app.exception_handler(context.NoData)
@app.exception_handler(Conflict)
@app.exception_handler(dataset.Busy)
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
    return {"status": "ok" if kg["connected"] else "degraded", "postgresql": pg, "evidence_graph": kg, "reasoning": llm.mode(), "data": (db.one("SELECT mode m FROM demo_state") or {"m": "empty"})["m"]}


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


# ---------------------------------------------------------------- forecast, roster and chat
@app.get("/state", tags=["company"])
def state(_: User = Depends(current)):
    """What is loaded, and which step comes next."""
    st = db.one("SELECT anchor_date,mode,org_name,notes FROM demo_state")
    run = db.one("SELECT id,status,headline,error,created_at FROM workflow_runs ORDER BY created_at DESC LIMIT 1")
    parts = {r["kind"]: {"rows": r["n"], "updated_at": r["updated_at"]} for r in db.q("SELECT kind,jsonb_array_length(rows) n,updated_at FROM company_parts")}
    days = db.one("SELECT min(work_date) a,max(work_date) b FROM workload_records WHERE run_id=''")
    return {"stage": st["mode"] if st else "empty", "organisation": st["org_name"] if st else None, "week_start": st["anchor_date"] if st else None, "notes": st["notes"] if st else [], "parts": parts, "run": run, "locked": bool(settings().judge_access_code),
            "employees": db.one("SELECT count(*) n FROM employees")["n"], "teams": db.q("SELECT t.name,d.name department,count(e.id) people FROM teams t JOIN departments d ON d.id=t.department_id LEFT JOIN employees e ON e.team_id=t.id GROUP BY t.id,d.id ORDER BY t.id"),
            "work_from": days["a"], "work_to": days["b"], "attendance_days": db.one("SELECT count(DISTINCT work_date) n FROM attendance_sheets")["n"]}


@app.get("/forecast", tags=["forecast"])
def forecast(_: User = Depends(current)):
    return forecasts.live()


@app.get("/roster", tags=["plan"])
def roster(plan_id: str | None = None, u: User = Depends(current)):
    """Next week's shifts per person. With a plan that is not applied yet, its changes are shown in place."""
    c = context.load()
    p = db.one("SELECT status FROM workforce_plans WHERE id=%s", (plan_id,)) if plan_id else None
    if plan_id and not p:
        raise HTTPException(404, "Plan not found")
    name = {e["id"]: e["display_name"] for e in db.q("SELECT id,display_name FROM employees")}
    acts = tools.as_actions(tools.plan_rows(plan_id), context.anchor()) if p else []
    new = {(a["employee_id"], a["day"]): a["to_shift_id"] for a in acts if a["action"] != "assign_task"}
    out = []
    for i, e in c["emps"].items():
        days = {**e["days"], **{d: s for (x, d), s in new.items() if x == i}}
        cells = [({"shift": c["slots"][days[d]]["type"], "team": c["teams"][c["slots"][days[d]]["team"]]["name"], "changed": (i, d) in new} if d in days else None) for d in range(7)]
        out.append({"code": e["code"], "name": e["code"] if u.role == "viewer" else name[i], "team": c["teams"][e["team"]]["name"], "days": cells, "away": sorted(e["absent"])})
    return {"week_start": c["anchor"], "people": out}


class Message(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=2000)


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    earlier: list[Message] = Field(default_factory=list, max_length=20)


@app.post("/chat", tags=["chat"], dependencies=[Depends(throttle("chat", 20, 60))])
def ask(b: Ask, _: User = Depends(need("manager"))):
    return chat.answer(b.question.strip(), [m.model_dump() for m in b.earlier])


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


# ---------------------------------------------------------------- settings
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
        dataset.lock_free(c)
        r = c.execute("SELECT value::float v,min_value::float lo,max_value::float hi FROM operating_rules WHERE key=%s FOR UPDATE", (key,)).fetchone()
        if not r:
            raise HTTPException(404, "Rule not found")
        if not r["lo"] <= b.value <= r["hi"]:
            raise HTTPException(422, f"Choose a value from {r['lo']:g} to {r['hi']:g}")
        c.execute("UPDATE operating_rules SET value=%s WHERE key=%s", (b.value, key))
        db.audit(u.actor, "rule.changed", key, {"from": r["v"], "to": b.value}, c)
    return {"key": key, "value": b.value}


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
    keep_names: bool = False                                  # store the name column, so that attendance sheets can be matched
    confirmed: bool                                           # "I am allowed to use this data here"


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
def company_file(which: Literal["template-people", "template-week", "example-people", "example-week"], _: User = Depends(current)):
    """Empty templates, and an invented hotel as an example of filled-in files."""
    kind, part = which.split("-")
    data = imports.template(part) if kind == "template" else imports.sample(part=part)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f"attachment; filename=workforce-{which}.xlsx"})


@app.post("/company/preview", tags=["company"], dependencies=[Depends(throttle("preview", 40, 60))])
def company_preview(b: Upload, _: User = Depends(need("manager"))):
    """Recognise sheets, columns and names. Nothing is stored."""
    return imports.preview(decode(b), b.choices)


@app.post("/company/load", tags=["company"], dependencies=[Depends(throttle("reset", 10, 60))])
def company_load(b: Load, u: User = Depends(need("manager"))):
    if not b.confirmed:
        raise HTTPException(422, "Confirm that you are allowed to use this data here")
    return imports.load(decode(b), b.choices, b.organisation.strip(), u.actor, b.keep_names)


@app.post("/company/clear", tags=["company"], dependencies=[Depends(throttle("reset", 10, 60))])
def company_clear(u: User = Depends(need("manager"))):
    dataset.clear(u.actor)
    return {"cleared": True}


# ---------------------------------------------------------------- daily attendance
class DayFile(BaseModel):
    files: list[OneFile] = Field(min_length=1, max_length=10)
    calendar_date: date


@app.get("/attendance/sheet.xlsx", tags=["attendance"])
def attendance_sheet(day: date, _: User = Depends(need("manager"))):
    return Response(attendance.blank_sheet(day), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": "attachment; filename=attendance.xlsx"})


@app.post("/attendance/file", tags=["attendance"], dependencies=[Depends(throttle("preview", 40, 60))])
def attendance_file(b: DayFile, _: User = Depends(need("manager"))):
    """Read an Excel or CSV attendance list. Nothing is stored."""
    return attendance.read_file(decode(Upload(files=b.files)), b.calendar_date)


@app.post("/attendance/rows", tags=["attendance"])
def attendance_rows(b: attendance.Rows, u: User = Depends(need("manager"))):
    return attendance.save_rows(b, u.actor)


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
