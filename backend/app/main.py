from dotenv import load_dotenv

load_dotenv()

import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from . import agents, auth, chat, llm, planning as P, uploads as U
from .auth import Me, limit, me
from .db import Approval, Assignment, Attendance, Employee, Event, Organisation, Plan, Run, SessionLocal, Task, WorkDay, clear_data, init_db

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
for name in ("httpx", "httpx2", "openai"):
    logging.getLogger(name).setLevel("WARNING")
STATIC = Path(__file__).parent / "static"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@asynccontextmanager
async def life(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Workforce Intelligence AI", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def safe_headers(request: Request, call_next):
    if int(request.headers.get("content-length") or 0) > 10_000_000:
        return JSONResponse({"detail": "The upload is too large."}, 413)
    r = await call_next(request)
    r.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
                      "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
    r.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
    return r


@app.exception_handler(U.BadFile)
async def bad_file(_, e):
    return JSONResponse({"detail": str(e)}, 422)


@app.exception_handler(OperationalError)
async def no_database(_, e):
    logging.getLogger("workforce").error("database: %s", type(e.orig).__name__)
    return JSONResponse({"detail": "The database cannot be reached right now. Try again in a minute."}, 503)


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/health")
def details():
    with SessionLocal() as db:
        db.execute(select(1))
    return {"status": "ok", "database": "connected", "ai": llm.name(), "agents": len(agents.AGENTS)}


# ---------------------------------------------------------------- accounts
class SignUp(BaseModel):
    company: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class LogIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@app.post("/api/signup")
def signup(b: SignUp, request: Request, response: Response):
    limit(request, "signup", 10, 3600)
    user = auth.sign_up(b.company.strip(), b.name.strip(), b.email, b.password, auth.maybe_me(request))
    auth.start_session(response, user.id, False)
    return {"ok": True}


@app.post("/api/login")
def login(b: LogIn, request: Request, response: Response):
    limit(request, "login", 20, 900)
    limit(request, "login:" + b.email.strip().lower(), 10, 900, everyone=True)
    auth.start_session(response, auth.log_in(b.email, b.password).id, False)
    return {"ok": True}


@app.post("/api/demo")
def demo(request: Request, response: Response):
    """The same demo opens again in this browser, with everything in it, also after logging out."""
    now = next((m for c in (auth.COOKIE, auth.DEMO) if (m := auth.maybe_me(request, c)) and m.demo), None)
    if not now:
        limit(request, "demo", 10, 3600)
    auth.start_session(response, now.user_id if now else auth.open_demo().id, True)
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


# ---------------------------------------------------------------- the page's data
def run_view(db, org_id: int) -> dict | None:
    r = db.scalar(select(Run).where(Run.org_id == org_id).order_by(Run.id.desc()).limit(1))
    if not r:
        return None
    done = {e.agent: e for e in db.scalars(select(Event).where(Event.run_id == r.id))}
    return {"id": r.id, "status": r.status, "note": r.note, "at": r.created_at.isoformat(),
            "agents": [{"key": k, "name": v[0], "status": done[k].status if k in done else "idle", "message": done[k].message if k in done else "", "evidence": json.loads(done[k].evidence or "{}") if k in done else {}} for k, v in agents.AGENTS.items()]}


def plan_view(db, org_id: int, p: Plan, who: dict, tasks: dict, gone=frozenset()) -> dict:
    d = json.loads(p.payload)
    people: dict = {}
    for a in d["allocations"]:
        e = people.setdefault(a["employee_id"], {"name": who.get(a["employee_id"], "Former employee"), "department": a["home"], "hours": 0, "days": [None] * 7})
        e["days"][d["days"].index(a["day"])] = {"department": a["department"], "hours": a["hours"], "extra": a["overtime"], "tasks": [tasks.get(t, "Task") for t, _ in a["tasks"]]}
        e["hours"] = round(e["hours"] + a["hours"], 1)
    return {"id": p.id, "title": p.title, "summary": p.summary, "status": p.status, "recommended": p.recommended, "gone": sorted(who.get(i, "Former employee") for i in people if i in gone or i not in who), "rows": sorted(people.values(), key=lambda r: (r["department"], r["name"])),
            **{k: d[k] for k in ("days", "need", "have", "coverage", "short_hours", "cost", "hours", "overtime_hours", "helper_shifts", "free_hours", "pay_known", "people", "proven")}}


@app.get("/api/state")
def state(request: Request):
    m = auth.maybe_me(request)
    if not m:
        return {"me": None}
    with SessionLocal() as db:
        org = db.get(Organisation, m.org_id)
        staff = db.scalars(select(Employee).where(Employee.org_id == m.org_id).order_by(Employee.department, Employee.name)).all()
        days = db.execute(select(func.count(WorkDay.id), func.min(WorkDay.day), func.max(WorkDay.day)).where(WorkDay.org_id == m.org_id)).one()
        tasks = db.scalars(select(Task).where(Task.org_id == m.org_id)).all()
        run = run_view(db, m.org_id)
        last = db.scalar(select(Plan).where(Plan.org_id == m.org_id, Plan.status.in_(("proposed", "approved", "executed"))).order_by(Plan.id.desc()).limit(1))
        plans = db.scalars(select(Plan).where(Plan.run_id == last.run_id).order_by(Plan.recommended.desc(), Plan.id)).all() if last else []
        seen = db.execute(select(Attendance.day, Employee.department, Attendance.status, func.count()).join(Employee, Employee.id == Attendance.employee_id).where(Attendance.org_id == m.org_id, Attendance.day >= date.today() - timedelta(days=400))
                          .group_by(Attendance.day, Employee.department, Attendance.status).order_by(Attendance.day.desc())).all()
        attendance: dict = {}
        for day, dep, status, k in seen:
            if (day, dep) in attendance or len(attendance) < 10:
                attendance.setdefault((day, dep), {"day": day.isoformat(), "department": dep, "present": 0, "late": 0, "absent": 0, "leave": 0})[status] = k
        recent: dict = {}
        if days[2]:
            for w in db.scalars(select(WorkDay).where(WorkDay.org_id == m.org_id, WorkDay.day > days[2] - timedelta(days=7))):
                recent.setdefault(w.day.isoformat(), {})[w.department] = w.hours
        gone = {e.id for e in staff if not e.active}
        who, names = {e.id: e.name for e in staff}, {t.id: t.title for t in tasks}
        return {"me": {"name": m.name, "email": m.email, "company": m.company, "demo": m.demo}, "rules": {"max_week_hours": org.max_week_hours, "overtime_rate": org.overtime_rate}, "ai": llm.name(),
                "counts": {"employees": sum(e.active for e in staff), "work_days": days[0], "work_from": days[1], "work_to": days[2], "tasks": sum(t.status == "open" for t in tasks), "attendance": len(attendance)},
                "employees": [{"id": e.id, "active": e.active, "name": e.name, "number": e.number, "department": e.department, "team": e.team, "role": e.role, "skills": e.skills, "hours": e.available_hours, "pay": e.hourly_cost, "also": P.split(e.also)} for e in staff],
                "tasks": [{"id": t.id, "title": t.title, "department": t.department, "skill": t.required_skill, "hours": t.hours_required, "done": t.hours_completed, "priority": t.priority} for t in tasks if t.status == "open"],
                "finished": [{"id": t.id, "title": t.title, "department": t.department} for t in tasks if t.status == "completed"][-15:], "work": recent,
                "picture": P.situation(db, m.org_id), "run": run, "plans": [plan_view(db, m.org_id, p, who, names, gone) for p in plans], "attendance": list(attendance.values())}


@app.get("/api/run")
def follow_run(m: Me = Depends(me)):
    with SessionLocal() as db:
        return run_view(db, m.org_id)


# ---------------------------------------------------------------- uploads
def not_busy(db, m: Me):
    """Data must not change under working agents."""
    db.scalar(select(Organisation).where(Organisation.id == m.org_id).with_for_update())
    if db.scalar(select(Run.id).where(Run.org_id == m.org_id, Run.status == "working").limit(1)):
        raise HTTPException(409, "The agents are working. Wait until they are finished.")


@app.post("/api/upload")
def upload(request: Request, files: list[UploadFile] = File(...), fix: str = Form("{}"), save: bool = Form(False), expect: str = Form(""), m: Me = Depends(me)):
    limit(request, "upload", 60, 600)
    try:
        fixed = json.loads(fix)
        assert isinstance(fixed, dict) and all(isinstance(v, dict) for v in fixed.values())
    except (ValueError, AssertionError):
        raise HTTPException(422, "The column choices could not be read.") from None
    data = [(f.filename or "file.xlsx", f.file.read(U.MAX_BYTES + 1)) for f in files[:10]]
    if any(U.image_type(raw) for _, raw in data):
        raise HTTPException(422, "This is a photo. Attendance photos go in the Daily attendance box.")
    with SessionLocal() as db:
        not_busy(db, m)
        return U.upload(db, m.org_id, data, fixed, save, expect)


@app.get("/api/fields")
def fields(m: Me = Depends(me)):
    return {k: {"label": v["label"], "fields": {f: s["label"] for f, s in v["fields"].items()}} for k, v in U.A.KINDS.items()}


@app.get("/api/template")
def template(kind: Literal["employees", "work", "tasks"], m: Me = Depends(me)):
    return Response(U.company_template(kind), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{U.A.KINDS[kind]["label"]} to fill in.xlsx"'})


# ---------------------------------------------------------------- employees, work and tasks changed on the page
class EmployeeForm(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    department: str = Field(min_length=1, max_length=80)
    number: str = Field("", max_length=40)
    team: str = Field("", max_length=80)
    role: str = Field("", max_length=80)
    skills: str = Field("", max_length=1000)
    hours: float = Field(40, ge=1, le=60)
    pay: float | None = Field(None, gt=0, le=10_000)
    also: list[str] = Field([], max_length=30)


def mine(db, table, row_id: int, m: Me):
    row = db.scalar(select(table).where(table.id == row_id, table.org_id == m.org_id))
    if not row:
        raise HTTPException(404, "This entry no longer exists. Reload the page.")
    return row


@app.get("/api/employees/excel")
def employees_excel(m: Me = Depends(me)):
    with SessionLocal() as db:
        return Response(U.employee_list(db, m.org_id), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="Employees.xlsx"'})


@app.post("/api/employees")
def add_employee(b: EmployeeForm, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        e = U.write_employee(db, m.org_id, None, b)
        db.commit()
        return {"id": e.id}


@app.put("/api/employees/{employee_id}")
def change_employee(employee_id: int, b: EmployeeForm, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        U.write_employee(db, m.org_id, mine(db, Employee, employee_id, m), b)
        db.commit()
    return {"ok": True}


@app.delete("/api/employees/{employee_id}")
def remove_employee(employee_id: int, forever: bool = False, m: Me = Depends(me)):
    """Removing keeps the attendance history and can be undone. `forever` deletes the person and the history."""
    with SessionLocal() as db:
        not_busy(db, m)
        e = mine(db, Employee, employee_id, m)
        open_shifts = db.scalars(select(Assignment).where(Assignment.employee_id == e.id, Assignment.day >= date.today())).all()
        days = len({a.day for a in open_shifts})
        for a in open_shifts:
            db.delete(a)
        db.flush()
        if forever:
            db.delete(e)
        else:
            e.active, e.assigned_hours = False, 0
        db.commit()
    return {"open_shifts": days}


@app.post("/api/employees/{employee_id}/restore")
def restore_employee(employee_id: int, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        mine(db, Employee, employee_id, m).active = True
        db.commit()
    return {"ok": True}


class WorkForm(BaseModel):
    day: date
    hours: dict[str, float] = Field(min_length=1, max_length=40)


@app.post("/api/work")
def add_work(b: WorkForm, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        U.write_work(db, m.org_id, b.day, b.hours)
        db.commit()
    return {"ok": True}


class TaskForm(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    department: str = Field(min_length=1, max_length=80)
    left: float = Field(gt=0, le=20_000)
    skill: str = Field("", max_length=80)
    priority: Literal["urgent", "high", "medium", "low"] = "medium"


@app.post("/api/tasks")
def add_task(b: TaskForm, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        U.write_task(db, m.org_id, None, b)
        db.commit()
    return {"ok": True}


@app.put("/api/tasks/{task_id}")
def change_task(task_id: int, b: TaskForm, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        U.write_task(db, m.org_id, mine(db, Task, task_id, m), b)
        db.commit()
    return {"ok": True}


@app.post("/api/tasks/{task_id}/{what}")
def mark_task(task_id: int, what: Literal["done", "open", "remove"], m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        mine(db, Task, task_id, m).status = {"done": "completed", "open": "open", "remove": "removed"}[what]
        db.commit()
    return {"ok": True}


@app.get("/api/attendance")
def attendance_day(day: date, m: Me = Depends(me)):
    """What is saved for one day: employee -> status."""
    with SessionLocal() as db:
        return dict(db.execute(select(Attendance.employee_id, Attendance.status).where(Attendance.org_id == m.org_id, Attendance.day == day)).all())


@app.get("/api/attendance/template")
def attendance_template(day: date, m: Me = Depends(me)):
    with SessionLocal() as db:
        return Response(U.attendance_template(db, m.org_id, day), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="Attendance {day.isoformat()}.xlsx"'})


@app.post("/api/attendance/read")
def read_attendance(request: Request, file: UploadFile = File(...), calendar: date = Form(...), department: str = Form(""), m: Me = Depends(me)):
    limit(request, "attendance", 30, 600)
    with SessionLocal() as db:
        return U.read_attendance(db, m.org_id, file.filename or "", file.file.read(U.MAX_BYTES + 1), department, calendar)


class Person(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    number: str = Field("", max_length=40)
    status: Literal["present", "late", "absent", "leave"]
    date: date
    department: str = Field(max_length=80)
    employee_id: int | None = None


class AttendanceList(BaseModel):
    calendar: date
    department_ok: bool
    accept: bool = False
    people: list[Person] = Field(min_length=1, max_length=5000)


@app.post("/api/attendance/save")
def save_attendance(b: AttendanceList, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        return U.save_attendance(db, m.org_id, b.calendar, b.accept, b.department_ok, b.people)


class Rules(BaseModel):
    max_week_hours: float = Field(ge=8, le=60)
    overtime_rate: float = Field(ge=1, le=3)


@app.put("/api/rules")
def rules(b: Rules, m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        org = db.get(Organisation, m.org_id)
        org.max_week_hours, org.overtime_rate = b.max_week_hours, b.overtime_rate
        db.commit()
    return {"ok": True}


@app.delete("/api/data")
def delete_data(m: Me = Depends(me)):
    with SessionLocal() as db:
        not_busy(db, m)
        clear_data(db, m.org_id)
        db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- agents, approval, execution
@app.post("/api/run")
def run_agents(request: Request, m: Me = Depends(me)):
    """Investigation and planning. This graph ends at the decision brief; it cannot approve or execute."""
    limit(request, "run", 12, 600)
    with SessionLocal() as db:
        not_busy(db, m)
        out = P.outlook(db, m.org_id)
        if not db.scalar(select(Employee.id).where(Employee.org_id == m.org_id, Employee.active).limit(1)):
            raise HTTPException(409, "Upload your employees first.")
        if not out or not out["departments"]:
            raise HTTPException(409, f"Upload at least {P.MIN_DAYS} days of daily work first.")
        r = Run(org_id=m.org_id)
        db.add(r)
        db.commit()
    agents.start(agents.planning_graph, {"org_id": m.org_id, "run_id": r.id}, "waiting for approval")
    return {"run_id": r.id}


class Decision(BaseModel):
    decision: Literal["approve", "reject"]


@app.post("/api/plans/{plan_id}/decision")
def decision(plan_id: int, b: Decision, m: Me = Depends(me)):
    """The human gate: only a logged-in administrator of this company can decide."""
    with SessionLocal() as db:
        not_busy(db, m)
        p = db.scalar(select(Plan).where(Plan.id == plan_id, Plan.org_id == m.org_id))
        if not p:
            raise HTTPException(404, "Plan not found.")
        if p.status != "proposed":
            raise HTTPException(409, "This plan is no longer waiting for a decision.")
        if b.decision == "approve" and (bad := P.check_plan(db, m.org_id, json.loads(p.payload))):
            raise HTTPException(409, f"Something changed since this plan was made: {bad[0]} Start the agents again for a new plan.")
        p.status = "approved" if b.decision == "approve" else "rejected"
        if b.decision == "approve":
            for other in db.scalars(select(Plan).where(Plan.run_id == p.run_id, Plan.id != p.id, Plan.status == "proposed")):
                other.status = "replaced"
        elif not db.scalar(select(Plan.id).where(Plan.run_id == p.run_id, Plan.id != p.id, Plan.status == "proposed").limit(1)):
            db.get(Run, p.run_id).status = "rejected"
        db.add(Approval(org_id=m.org_id, plan_id=p.id, user_id=m.user_id, decision=b.decision))
        event = db.scalar(select(Event).where(Event.run_id == p.run_id, Event.agent == "approval"))
        if event and b.decision == "approve":
            event.status, event.message = "completed", f"{m.name} approved the {p.title}."
        db.commit()
        return {"status": p.status}


@app.post("/api/plans/{plan_id}/execute")
def execute(plan_id: int, m: Me = Depends(me)):
    """Starts the separate execution graph. It refuses any plan that is not approved."""
    with SessionLocal() as db:
        not_busy(db, m)
        p = db.scalar(select(Plan).where(Plan.id == plan_id, Plan.org_id == m.org_id))
        if not p:
            raise HTTPException(404, "Plan not found.")
        if p.status != "approved":
            raise HTTPException(403, "Only an approved plan can be executed.")
        db.get(Run, p.run_id).status = "working"
        db.commit()
    agents.start(agents.execution_graph, {"org_id": m.org_id, "run_id": p.run_id, "plan_id": p.id, "user_id": m.user_id}, "finished")
    return {"run_id": p.run_id}


@app.get("/api/plans/{plan_id}/excel")
def plan_excel(plan_id: int, m: Me = Depends(me)):
    with SessionLocal() as db:
        p = db.scalar(select(Plan).where(Plan.id == plan_id, Plan.org_id == m.org_id))
        if not p:
            raise HTTPException(404, "Plan not found.")
        v = plan_view(db, m.org_id, p, dict(db.execute(select(Employee.id, Employee.name).where(Employee.org_id == m.org_id)).all()), dict(db.execute(select(Task.id, Task.title).where(Task.org_id == m.org_id)).all()))
    cell = lambda r, d: "" if not d else f"{d['hours']:g} h" + (f" in {d['department']}" if d["department"] != r["department"] else "") + (" (extra shift)" if d["extra"] else "")
    rows = [[r["name"], r["department"], *(cell(r, d) for d in r["days"]), r["hours"]] for r in v["rows"]]
    return Response(U.book([("Shift plan", ["Name", "Department", *(f"{date.fromisoformat(d):%a %d %b}" for d in v["days"]), "Hours"], rows, f"{p.title}. Status: {p.status}.")]), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="Shift plan {p.week_start.isoformat()}.xlsx"'})


# ---------------------------------------------------------------- chatbot
class Message(BaseModel):
    role: Literal["user", "bot"]
    text: str = Field(max_length=3000)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=600)
    history: list[Message] = Field([], max_length=20)


@app.post("/api/chat")
def ask(b: Question, request: Request, m: Me = Depends(me)):
    limit(request, "chat", 20, 300)
    with SessionLocal() as db:
        return chat.answer(db, m.org_id, b.question, [h.model_dump() for h in b.history])
