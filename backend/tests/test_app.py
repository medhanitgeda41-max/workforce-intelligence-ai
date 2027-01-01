import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import agents, chat, llm, planning as P, uploads as U
from app.db import Assignment, Employee, Organisation, Plan, SessionLocal, User
from app.main import app

from . import company as C
from .conftest import PASSWORD


def up(c, data=None, save=True, name="hotel.xlsx", fix=None):
    return c.post("/api/upload", files={"files": (name, data or C.company())}, data={"save": str(save).lower(), "fix": json.dumps(fix or {})})


def state(c):
    return c.get("/api/state").json()


@pytest.fixture
def ready(client):
    assert up(client).status_code == 200
    return client


# accounts ------------------------------------------------------------
def test_signup_login_logout(new):
    c = new()
    assert state(c)["me"]["company"] == "Test Hotel"
    c.post("/api/logout")
    assert state(c)["me"] is None and c.get("/api/run").status_code == 401
    assert c.post("/api/login", json={"email": c.email, "password": "wrong-password"}).status_code == 401
    assert c.post("/api/login", json={"email": c.email.upper(), "password": PASSWORD}).status_code == 200
    assert state(c)["me"]["email"] == c.email
    assert TestClient(app).post("/api/signup", json={"company": "X", "name": "Y", "email": c.email, "password": PASSWORD}).status_code == 409
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == c.email))
        assert PASSWORD not in u.password_hash and len(u.password_hash) > 100


@pytest.mark.parametrize("email,password", [("nope", "long-enough-1"), ("a@b.co", "short")])
def test_signup_rules(email, password):
    assert TestClient(app).post("/api/signup", json={"company": "X", "name": "Y", "email": email, "password": password}).status_code == 422


def test_password_guessing_is_limited(new):
    c = new()
    codes = [c.post("/api/login", json={"email": c.email, "password": f"guess-{i}-xxxx"}).status_code for i in range(12)]
    assert codes[0] == 401 and codes[-1] == 429


def test_new_accounts_and_demos_are_empty_and_separate(new):
    a, b, d, e = new(), new(), TestClient(app), TestClient(app)
    d.post("/api/demo"), e.post("/api/demo")
    for c in (a, b, d, e):
        s = state(c)
        assert s["counts"]["employees"] == s["counts"]["work_days"] == s["counts"]["tasks"] == 0 and not s["plans"] and s["run"] is None
    assert up(a).status_code == 200 and up(d).status_code == 200
    a.post("/api/run")
    assert state(a)["counts"]["employees"] == state(d)["counts"]["employees"] == 39
    assert state(b)["counts"]["employees"] == state(e)["counts"]["employees"] == 0
    plan = state(a)["plans"][0]["id"]
    assert b.post(f"/api/plans/{plan}/decision", json={"decision": "approve"}).status_code == 404
    assert b.post(f"/api/plans/{plan}/execute").status_code == 404 and b.get(f"/api/plans/{plan}/excel").status_code == 404
    b.delete("/api/data")
    assert state(a)["counts"]["employees"] == 39


def test_demo_does_everything_and_can_be_kept():
    d = TestClient(app)
    d.post("/api/demo")
    up(d)
    d.post("/api/logout")                               # logging out loses nothing: the button opens the same demo
    assert state(d)["me"] is None
    d.post("/api/demo")
    assert state(d)["counts"]["employees"] == 39 and state(d)["me"]["demo"]
    d.post("/api/run")
    p = state(d)["plans"][0]["id"]
    assert d.post(f"/api/plans/{p}/decision", json={"decision": "approve"}).status_code == 200 and d.post(f"/api/plans/{p}/execute").status_code == 200
    from .conftest import mail
    assert d.post("/api/signup", json={"company": "Kept Ltd", "name": "K", "email": next(mail), "password": PASSWORD}).status_code == 200
    s = state(d)
    assert s["me"] == {**s["me"], "company": "Kept Ltd", "demo": False} and s["counts"]["employees"] == 39
    d.post("/api/logout")
    d.post("/api/demo")                                 # the old demo key must not open the new password-protected account
    assert state(d)["me"]["demo"] and state(d)["counts"]["employees"] == 0


def test_only_unused_demos_are_removed():
    from datetime import datetime, timezone
    used, unused = TestClient(app), TestClient(app)
    for c in (used, unused):
        c.post("/api/demo")
    up(used)
    with SessionLocal.begin() as db:
        for o in db.scalars(select(Organisation).where(Organisation.is_demo)):
            o.created_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    TestClient(app).post("/api/demo")
    assert state(used)["counts"]["employees"] == 39 and state(unused)["me"] is None


# uploads -------------------------------------------------------------
def test_preview_stores_nothing(client):
    r = up(client, save=False).json()
    assert r["counts"]["employees"]["rows"] == 39 and r["counts"]["work"]["rows"] == 280 and r["counts"]["tasks"]["rows"] == 3
    assert [s["kind"] for s in r["sheets"]] == ["employees", "work", "tasks"] and state(client)["counts"]["employees"] == 0


def test_upload_twice_changes_nothing(ready):
    assert up(ready).json()["counts"]["employees"]["new"] == 0
    assert state(ready)["counts"] == {**state(ready)["counts"], "employees": 39, "work_days": 280, "tasks": 3}


def test_leavers_monthly_pay_and_csv(client):
    csv = "Name,Department,Salary,Weekly hours,Mobile\nAmal Said,Store,5200,40,0501\nBen Ode,store,5200,40,0502\n"
    r = up(client, csv.encode(), name="people.csv").json()
    assert state(client)["employees"][0]["pay"] == 30 and {e["department"] for e in state(client)["employees"]} == {"Store"}
    assert next(c for c in r["sheets"][0]["columns"] if c["header"] == "Mobile")["field"] is None
    r = up(client, b"Name,Department\nAmal Said,Store\n", name="people.csv").json()
    assert state(client)["counts"]["employees"] == 1 and "no longer working" in " ".join(r["notes"])


def test_own_column_choice(client):
    raw = b"Who,Where,Zzz\nAmal Said,Store,1\nBen Ode,Cafe,2\n"
    assert up(client, raw, name="x.csv").status_code == 422
    fix = {"x": {"kind": "employees", "columns": {"Who": "name", "Where": "department"}}}
    assert up(client, raw, name="x.csv", fix=fix).status_code == 200 and state(client)["counts"]["employees"] == 2


def test_bad_files(client):
    assert up(client, b"not excel").status_code == 422 and up(client, b"\x89PNG\r\n\x1a\nxx", name="a.png").status_code == 422
    assert client.get("/api/template?kind=work").content[:2] == b"PK"
    with_future = f"Date,Department,Hours of work\n{date.today() + timedelta(days=3)},Store,5\n".encode()
    assert up(client, with_future, name="w.csv").status_code == 422


# attendance ----------------------------------------------------------
def read(c, raw, calendar=C.LAST, dep="", name="a.xlsx"):
    return c.post("/api/attendance/read", files={"file": (name, raw)}, data={"calendar": calendar.isoformat(), "department": dep})


def save(c, r, calendar=C.LAST, accept=False):
    people = [{k: p[k] for k in ("name", "number", "status", "date", "department", "employee_id")} for p in r["people"]]
    return c.post("/api/attendance/save", json={"calendar": calendar.isoformat(), "department_ok": r["department_ok"], "accept": accept, "people": people})


def test_attendance_file(ready):
    r = read(ready, C.attendance()).json()
    assert r["date_ok"] and len(r["people"]) == 39 and all(p["employee_id"] for p in r["people"])
    assert save(ready, r).json()["new"] == [] and sum(a["absent"] for a in state(ready)["attendance"]) == 4
    later = C.LAST + timedelta(days=1)
    r = read(ready, C.attendance(), later).json()
    assert not r["date_ok"] and "1 day earlier" in r["date_message"]
    assert save(ready, r, later).status_code == 422 and save(ready, r, later, True).status_code == 200


def test_photo_registers_new_people(ready, monkeypatch):
    day = C.LAST
    monkeypatch.setattr(llm, "ask", lambda *a, **k: {"is_attendance_sheet": True, "date_written": day.strftime("%d/%m/%Y"), "day_written": day.strftime("%A"), "department_written": "Front Desk Dept",
                                                     "people": [["Aisha Haddad", None, "P", None, True], ["Omar Sylva", None, "Absent", None, False], ["Brand New", None, "late", None, True]]})
    r = read(ready, b"\xff\xd8\xff123", dep="Front Desk", name="p.jpg").json()
    assert r["date_ok"] and r["department_ok"] and [p["how"] for p in r["people"]] == ["name", "similar", "new"]
    assert save(ready, r).json()["new"] == ["Brand New"] and state(ready)["counts"]["employees"] == 40
    assert not read(ready, b"\xff\xd8\xff123", dep="Housekeeping", name="p.jpg").json()["department_ok"]


def test_absence_lowers_capacity(ready):
    before = state(ready)["picture"]["departments"]["Front Desk"]["have"]
    for i in range(3):
        d = C.LAST - timedelta(days=i)
        save(ready, read(ready, C.attendance(d), d).json(), d)
    s = state(ready)["picture"]["departments"]["Front Desk"]
    assert s["presence"] == .9 and sum(s["have"]) < sum(before)


# agents --------------------------------------------------------------
def test_ten_agents_gate_and_execution(ready):
    assert set(agents.planning_graph.get_graph().nodes) >= {"monitor", "skills", "productivity", "forecast", "optimise", "risk", "approval"}
    assert set(agents.execution_graph.get_graph().nodes) >= {"execution", "verification", "learning"} and "monitor" not in agents.execution_graph.get_graph().nodes
    ready.post("/api/run")
    s = state(ready)
    assert s["run"]["status"] == "waiting for approval" and [a["status"] for a in s["run"]["agents"]] == ["completed"] * 6 + ["waiting"] + ["idle"] * 3
    plans = s["plans"]
    assert sum(p["recommended"] for p in plans) == 1 and all(p["status"] == "proposed" for p in plans)
    best = plans[0]
    assert ready.post(f"/api/plans/{best['id']}/execute").status_code == 403
    with SessionLocal() as db:
        assert not db.scalar(select(Assignment.id).where(Assignment.plan_id == best["id"]))
    assert ready.post(f"/api/plans/{best['id']}/decision", json={"decision": "approve"}).status_code == 200
    assert ready.post(f"/api/plans/{best['id']}/decision", json={"decision": "approve"}).status_code == 409
    ready.post(f"/api/plans/{best['id']}/execute")
    s = state(ready)
    assert s["run"]["status"] == "finished" and all(a["status"] == "completed" for a in s["run"]["agents"]), s["run"]
    with SessionLocal() as db:
        rows = db.scalars(select(Assignment).where(Assignment.plan_id == best["id"])).all()
        assert abs(sum(r.hours for r in rows) - best["hours"]) < .5 and sum(r.task_id is not None for r in rows) >= 3
    assert ready.get(f"/api/plans/{best['id']}/excel").content[:2] == b"PK"


def test_plans_follow_the_rules_and_numbers_add_up(ready):
    with SessionLocal() as db:
        org = db.scalar(select(User.org_id).where(User.email == ready.email))
        plans = P.build_plans(db, org)
        for p in plans:
            assert P.check_plan(db, org, p) == []
            cost = sum(a["hours"] * a["pay"] * (1.25 if a["overtime"] else 1) for a in p["allocations"])
            assert abs(cost - p["cost"]) < .05 and p["helper_shifts"] == sum(a["home"] != a["department"] for a in p["allocations"])
        by = {p["title"]: p for p in plans}
        assert by["Minimal-change plan"]["overtime_hours"] == by["Minimal-change plan"]["helper_shifts"] == 0
        assert plans[0]["short_hours"] <= min(p["short_hours"] for p in plans) + 1
        bad = json.loads(json.dumps(plans[0]))
        bad["allocations"].append(dict(bad["allocations"][0]))
        assert P.check_plan(db, org, bad)


def test_verification_catches_a_wrong_database(ready, monkeypatch):
    ready.post("/api/run")
    p = state(ready)["plans"][0]["id"]
    ready.post(f"/api/plans/{p}/decision", json={"decision": "approve"})
    real = P.saved_shifts
    monkeypatch.setattr(P, "saved_shifts", lambda *a: real(*a)[1:])
    ready.post(f"/api/plans/{p}/execute")
    run = state(ready)["run"]
    assert run["status"] == "stopped" and run["agents"][8]["status"] == "failed" and run["agents"][9]["status"] == "idle"
    with SessionLocal() as db:
        assert db.get(Plan, p).status == "failed" and not db.scalar(select(Assignment.id).where(Assignment.plan_id == p))


def test_reject(ready):
    ready.post("/api/run")
    for p in state(ready)["plans"]:
        ready.post(f"/api/plans/{p['id']}/decision", json={"decision": "reject"})
    assert state(ready)["run"]["status"] == "rejected"


def test_run_needs_data(client):
    assert client.post("/api/run").status_code == 409


def test_forecast_is_compared_with_reality(client):
    up(client, C.company(C.LAST - timedelta(days=7)))
    client.post("/api/run")
    up(client, C.company())
    check = state(client)["picture"]["outlook"]["checks"][0]
    assert 0 < check["error_pct"] < 12 and check["actual"] > 1000


def test_invented_numbers_are_dropped(ready, monkeypatch):
    monkeypatch.setattr(llm, "ask", lambda *a, **k: {"assessment": "You will save 99999 dirhams.", "risk": "", "recommendation": ""})
    ready.post("/api/run")
    a = state(ready)["run"]["agents"][0]
    assert "99999" not in a["message"] and a["evidence"]["by"] == "calculated"


# chatbot -------------------------------------------------------------
def test_chat_hides_names_and_checks_numbers(ready, monkeypatch):
    save(ready, read(ready, C.attendance()).json())
    sent = []

    def fake(prompt, *a, **k):
        sent.append(prompt)
        return {"answer": "Absent: Person-A."}
    monkeypatch.setattr(llm, "ask", fake)
    r = ready.post("/api/chat", json={"question": "Who was absent yesterday?"}).json()
    assert "Person" not in r["answer"] and not any(f"{x[1]}" in sent[0] for x in C.staff_rows())
    monkeypatch.setattr(llm, "ask", lambda *a, **k: {"answer": "Exactly 4711 hours."})
    assert "4711" not in ready.post("/api/chat", json={"question": "How many hours next week?"}).json()["answer"]
    monkeypatch.undo()
    assert "No AI key" in ready.post("/api/chat", json={"question": "Will Housekeeping be busy?"}).json()["answer"]


def test_small_and_empty_cases(client):
    up(client, b"Name,Department\nAmal Said,Store\n", name="p.csv")
    s = state(client)
    assert s["picture"]["departments"]["Store"]["need"] is None
    rows = "\n".join(f"{C.LAST - timedelta(days=i)},Store,{0 if (C.LAST - timedelta(days=i)).weekday() == 6 else 9}" for i in range(40))
    up(client, f"Date,Department,Hours\n{rows}\n".encode(), name="w.csv")
    client.post("/api/run")
    s = state(client)
    assert s["plans"] and s["plans"][0]["cost"] is None and s["run"]["status"] == "waiting for approval"


# employees on the page -----------------------------------------------
def test_manage_employees(ready, new):
    form = {"name": "New Person", "department": "front desk", "hours": 40, "skills": "Reception", "also": ["Maintenance", "Nowhere"]}
    i = ready.post("/api/employees", json=form).json()["id"]
    e = next(x for x in state(ready)["employees"] if x["id"] == i)
    assert e["department"] == "Front Desk" and e["also"] == ["Maintenance"]
    assert ready.post("/api/employees", json=form).status_code == 422                      # the same person twice
    assert ready.put(f"/api/employees/{i}", json={**form, "number": "H101"}).status_code == 422   # somebody else's ID
    assert ready.put(f"/api/employees/{i}", json={**form, "hours": 60}).status_code == 422
    assert ready.put(f"/api/employees/{i}", json={**form, "department": "Maintenance", "pay": 33}).status_code == 200
    other = new()
    assert other.delete(f"/api/employees/{i}").status_code == other.put(f"/api/employees/{i}", json=form).status_code == other.post(f"/api/employees/{i}/restore").status_code == 404
    ready.delete(f"/api/employees/{i}")
    assert state(ready)["counts"]["employees"] == 39
    ready.post(f"/api/employees/{i}/restore")
    assert state(ready)["counts"]["employees"] == 40
    ready.delete(f"/api/employees/{i}?forever=true")
    assert len(state(ready)["employees"]) == 39
    assert ready.get("/api/employees/excel").content[:2] == b"PK"


def test_removed_person_cannot_be_in_an_approved_plan(ready):
    ready.post("/api/run")
    s = state(ready)
    gone = s["employees"][0]
    ready.delete(f"/api/employees/{gone['id']}")
    p = s["plans"][0]["id"]
    r = ready.post(f"/api/plans/{p}/decision", json={"decision": "approve"})
    assert r.status_code == 409 and "Start the agents again" in r.json()["detail"] and gone["name"] in state(ready)["plans"][0]["gone"]


def test_removing_opens_the_saved_shifts(ready):
    ready.post("/api/run")
    p = state(ready)["plans"][0]["id"]
    ready.post(f"/api/plans/{p}/decision", json={"decision": "approve"}), ready.post(f"/api/plans/{p}/execute")
    assert ready.delete(f"/api/employees/{state(ready)['employees'][0]['id']}").json()["open_shifts"] >= 4


def test_downloaded_list_can_be_uploaded_again(ready):
    before = state(ready)["employees"]
    assert up(ready, ready.get("/api/employees/excel").content).json()["counts"]["employees"]["new"] == 0
    assert state(ready)["employees"] == before


def test_work_typed_by_hand_and_tasks(ready):
    today = date.today().isoformat()
    assert ready.post("/api/work", json={"day": today, "hours": {"Front Desk": 70, "Housekeeping": 99.5}}).status_code == 200
    s = state(ready)
    assert s["work"][today] == {"Front Desk": 70, "Housekeeping": 99.5} and s["counts"]["work_days"] == 282
    assert ready.post("/api/work", json={"day": today, "hours": {"Nowhere": 5}}).status_code == 422
    assert ready.post("/api/work", json={"day": (date.today() + timedelta(days=2)).isoformat(), "hours": {"Front Desk": 5}}).status_code == 422
    ready.post(f"/api/tasks/{s['tasks'][0]['id']}/done")
    assert state(ready)["counts"]["tasks"] == 2


@pytest.mark.parametrize("csv,kind,want", [
    ("Sr No,Worker,Branch,Line Manager,Phone No\n1,Amal Said,Store,Omar,050\n2,Ben Ode,Cafe,Omar,051\n", "employees", {"Worker": "name", "Branch": "department", "Line Manager": None, "Phone No": None, "Sr No": None}),
    ("First Name,Last Name,Dept\nAmal,Said,Store\nBen,Ode,Cafe\n", "employees", {"First Name": "first_name", "Last Name": "last_name", "Dept": "department"}),
    ("Day,Unit,Man hours,Customers\n2026-11-01,Store,40,300\n2026-11-02,Store,30,200\n", "work", {"Man hours": "hours", "Customers": None}),
    ("Item,Cost,Supplier\nChairs,300,Shop\nDesk,500,Shop\n", "", {"Item": None, "Cost": None, "Supplier": None})])
def test_headings_are_recognised_but_never_guessed(client, csv, kind, want):
    s = up(client, csv.encode(), save=False, name="x.csv").json()["sheets"][0]
    got = {c["header"]: c["field"] for c in s["columns"]}
    assert s["kind"] == kind and got == {**got, **want}


def test_one_column_per_department(ready):
    raw = f"Date,Front Desk,Housekeeping,Customers\n{C.LAST},61,81,400\n{C.LAST - timedelta(days=1)},62,82,500\n".encode()
    r = up(ready, raw, name="wide.csv").json()
    assert r["counts"]["work"]["rows"] == 4 and "Customers" in " ".join(r["notes"]) and state(ready)["work"][C.LAST.isoformat()]["Front Desk"] == 61


def test_empty_cells_stay_empty():
    t = U.read_sheets(U.book([("Employees", ["Name", "Team"], [["Amal", ""], ["=1+1", "x"]], None)]))[0]
    assert [r for _, r in t["rows"]] == [["Amal", None], ["'=1+1", "x"]]


def test_tasks_are_typed_and_changed(ready, new):
    form = {"title": "Paint the hall", "department": "Maintenance", "left": 9, "priority": "high"}
    assert ready.post("/api/tasks", json=form).status_code == 200
    t = next(x for x in state(ready)["tasks"] if x["title"] == "Paint the hall")
    ready.put(f"/api/tasks/{t['id']}", json={**form, "left": 4, "skill": "Electrical"})
    t = next(x for x in state(ready)["tasks"] if x["id"] == t["id"])
    assert t["hours"] - t["done"] == 4 and t["skill"] == "Electrical"
    assert ready.post("/api/tasks", json={**form, "department": "Nowhere"}).status_code == 422
    assert new().put(f"/api/tasks/{t['id']}", json=form).status_code == 404
    for what, n in (("done", 3), ("open", 4), ("remove", 3)):
        ready.post(f"/api/tasks/{t['id']}/{what}")
        assert state(ready)["counts"]["tasks"] == n


def test_attendance_is_ticked_and_changed(ready):
    e, day = state(ready)["employees"][0], date.today().isoformat()
    tick = lambda s, d=day: ready.post("/api/attendance/save", json={"calendar": d, "department_ok": True, "people": [{"name": e["name"], "status": s, "date": d, "department": e["department"], "employee_id": e["id"]}]})
    tick("present"), tick("late")
    assert ready.get(f"/api/attendance?day={day}").json() == {str(e["id"]): "late"}
    assert tick("present", (date.today() + timedelta(days=2)).isoformat()).status_code == 422
