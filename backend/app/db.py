"""Tables. On Render they live in Supabase PostgreSQL; on a laptop SQLite is enough.

Every row belongs to one organisation, and every account belongs to one organisation,
so companies never see each other's data. The database starts empty: nothing is seeded.
"""
import os
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, MetaData, String, Text, UniqueConstraint, create_engine, delete, event, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def database_url() -> str:
    """Accept the address as copied from Supabase, also with symbols in the password."""
    url = os.getenv("DATABASE_URL", "sqlite:///./workforce.db").strip().strip("'\"")
    m = re.fullmatch(r"postgres(?:ql)?(?:\+\w+)?://([^:/@]+):(.*)@([^@]+)", url, re.S)
    if not m:
        return url
    user, password, rest = m.groups()
    if not re.fullmatch(r"(?:[A-Za-z0-9._~!$&'()*+,;=-]|%[0-9A-Fa-f]{2})*", password):
        password = quote(password, safe="")
    return f"postgresql+psycopg://{user}:{password}@{rest}"


URL = database_url()
LITE = URL.startswith("sqlite")
if LITE and os.getenv("RENDER"):
    raise RuntimeError("DATABASE_URL is missing: accounts and data would be lost at every restart")
SCHEMA = None if LITE else "workforce"            # a private schema: Supabase does not publish it through its public API
engine = create_engine(URL, connect_args={"check_same_thread": False} if LITE else {}, pool_pre_ping=True, **({} if LITE else {"pool_size": 5, "max_overflow": 3, "pool_recycle": 600}))
SessionLocal = sessionmaker(bind=engine, autoflush=True, expire_on_commit=False)
if LITE:
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))


def now():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


def org_column():
    return mapped_column(ForeignKey("organisations.id" if LITE else f"{SCHEMA}.organisations.id", ondelete="CASCADE"), index=True)


def ref(table: str, **kw):
    return mapped_column(ForeignKey(f"{table}.id" if LITE else f"{SCHEMA}.{table}.id", ondelete="CASCADE"), **kw)


class Organisation(Base):
    __tablename__ = "organisations"
    __table_args__ = {"sqlite_autoincrement": True}     # a number is never used twice, so an old login can never open a new account
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    max_week_hours: Mapped[float] = mapped_column(Float, default=48)
    overtime_rate: Mapped[float] = mapped_column(Float, default=1.25)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"sqlite_autoincrement": True}     # a number is never used twice, so an old login can never open a new account
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str | None] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Employee(Base):
    __tablename__ = "employees"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    number: Mapped[str] = mapped_column(String(40), default="")
    name: Mapped[str] = mapped_column(String(100))
    department: Mapped[str] = mapped_column(String(80))
    team: Mapped[str] = mapped_column(String(80), default="")
    role: Mapped[str] = mapped_column(String(80), default="")
    skills: Mapped[str] = mapped_column(Text, default="")
    also: Mapped[str] = mapped_column(Text, default="")           # other departments this person can work in
    available_hours: Mapped[float] = mapped_column(Float, default=40)
    assigned_hours: Mapped[float] = mapped_column(Float, default=0)
    hourly_cost: Mapped[float | None] = mapped_column(Float)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    title: Mapped[str] = mapped_column(String(160))
    department: Mapped[str] = mapped_column(String(80))
    required_skill: Mapped[str] = mapped_column(String(80), default="")
    hours_required: Mapped[float] = mapped_column(Float)
    hours_completed: Mapped[float] = mapped_column(Float, default=0)
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(30), default="open")


class WorkDay(Base):
    """Hours of work a department really had on one day. The forecast is made from these."""
    __tablename__ = "work_days"
    __table_args__ = (UniqueConstraint("org_id", "department", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    department: Mapped[str] = mapped_column(String(80))
    day: Mapped[date] = mapped_column(Date)
    hours: Mapped[float] = mapped_column(Float)


class Attendance(Base):
    __tablename__ = "attendance"
    __table_args__ = (UniqueConstraint("employee_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    employee_id: Mapped[int] = ref("employees")
    day: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(10))               # present, late, absent, leave


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    status: Mapped[str] = mapped_column(String(40), default="working")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    run_id: Mapped[int] = ref("runs")
    title: Mapped[str] = mapped_column(String(160))
    summary: Mapped[str] = mapped_column(Text)
    payload: Mapped[str] = mapped_column(Text)                    # the real allocations, as JSON
    week_start: Mapped[date] = mapped_column(Date)
    recommended: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(30), default="proposed")   # proposed, approved, rejected, executed, replaced
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    plan_id: Mapped[int] = ref("plans")
    user_id: Mapped[int] = ref("users")
    decision: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Assignment(Base):
    """One person, one day, one piece of work. Only the execution agent writes these."""
    __tablename__ = "assignments"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    plan_id: Mapped[int] = ref("plans")
    employee_id: Mapped[int] = ref("employees")
    task_id: Mapped[int | None] = ref("tasks", nullable=True)
    department: Mapped[str] = mapped_column(String(80))           # where the work is, not where the person belongs
    day: Mapped[date] = mapped_column(Date)
    hours: Mapped[float] = mapped_column(Float)
    overtime: Mapped[bool] = mapped_column(Boolean, default=False)
    week_start: Mapped[date] = mapped_column(Date, index=True)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = org_column()
    run_id: Mapped[int] = ref("runs", index=True)
    agent: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


DATA = (Event, Assignment, Approval, Plan, Run, Attendance, WorkDay, Task, Employee)


def init_db():
    if SCHEMA:
        with engine.begin() as c:
            c.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    Base.metadata.create_all(engine)
    with SessionLocal.begin() as db:                # a run cannot survive a restart of the server
        for r in db.query(Run).filter(Run.status == "working"):
            r.status, r.note = "stopped", "The server restarted. Start the agents again."


def clear_data(db, org_id: int):
    for t in DATA:
        db.execute(delete(t).where(t.org_id == org_id))


def remove_unused_demos(db):
    """Only demos that never held any data. A demo somebody works in is kept like a normal account."""
    db.execute(delete(Organisation).where(Organisation.is_demo, Organisation.created_at < now() - timedelta(days=30), *(~Organisation.id.in_(select(t.org_id)) for t in (Employee, WorkDay, Task))))
