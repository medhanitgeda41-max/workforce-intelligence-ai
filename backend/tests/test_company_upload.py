"""Recognising a company's own words, and running the agents on its file."""
import base64
import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from app import aliases as A, dataset, db, imports, llm, main
from .conftest import decide, status

EMP, WORK = A.KINDS["employees"]["fields"], A.KINDS["workload"]["fields"]


@pytest.mark.parametrize("heading", ["Employee ID", "Staff No.", "Emp #", "EmpNo", "EMPLOYEE_CODE", "Personnel No", "رقم الموظف", "Employe ID", "ID Employee"])
def test_many_words_for_employee_id(heading):
    assert A.score(heading, EMP["employee_id"], ["A1", "A2"])[0] >= .72


def test_remarks_in_brackets_do_not_hide_the_name():
    assert A.score("Rate (AED)", EMP["hourly_rate"], [40])[0] >= .85
    assert A.score("Level (1 to 5)", A.KINDS["skills"]["fields"]["level"], [4])[0] >= .85


def test_contents_must_match_the_heading():
    assert A.score("Date", WORK["date"], ["2027-01-04"])[0] == 1
    assert A.score("Date", WORK["date"], ["Reception", "Kitchen"])[0] < .72


def test_each_field_is_used_once_and_personal_columns_are_left_out():
    m = {c["header"]: c for c in A.match_columns("employees", ["Staff No.", "Employee Name", "Section", "Passport No", "E-mail", "Favourite colour"], [["1"], ["Ann"], ["Desk"], ["X1"], ["a@b.c"], ["red"]], {})}
    assert m["Staff No."]["field"] == "employee_id" and m["Section"]["field"] == "team"
    assert all(m[h]["field"] is None and m[h]["how"] == "personal" for h in ("Employee Name", "Passport No", "E-mail"))
    assert m["Favourite colour"]["how"] == "none"


def test_team_names():
    n = A.Names()
    for t in ("Front Desk", "Team 1", "Housekeeping A", "Contact Centre"):
        n.find(t, True)
    assert [n.find(t, False) for t in ("front-desk", "Frnt Desk", "Contact Center", "CC")] == ["Front Desk", "Front Desk", "Contact Centre", "Contact Centre"]
    assert n.find("Team 2", False) is None and n.find("Housekeeping B", False) is None and n.find("Spa", False) is None


def test_values():
    d = A.date_parser(["03/04/2027", "25/04/2027"])
    assert d("03/04/2027") == date(2027, 4, 3)                           # day first, as in the UAE
    assert A.date_parser(["04/25/2027"])("03/04/2027") == date(2027, 3, 4)  # unless the column proves otherwise
    assert A.date_parser([])("4 Jan 2027") == date(2027, 1, 4) and A.date_parser([])("31/02/2027") is None
    assert [A.to_shift(x) for x in ("AM", "PM", "Night shift", "06:00", "2:00 pm", "23:00", "مسائي", "??")] == ["Morning", "Afternoon", "Night", "Morning", "Afternoon", "Night", "Afternoon", None]
    assert [A.to_level(x) for x in ("Expert", 3, "4/5", 80)] == [5, 3, 4, 4]
    assert A.to_id(101.0) == A.to_id("0101") == "101" and A.to_number("AED 1,250.50") == 1250.5 and A.to_number("١٢٣") == 123


def test_sample_hotel_is_recognised_without_help():
    p = imports.preview(imports.sample())
    assert p["ready"] and {s["kind"] for s in p["sheets"]} == set(A.KINDS)
    assert {(x["from"], x["to"]) for x in p["same_names"]} >= {("front-desk", "Front Desk"), ("Housekeping", "Housekeeping")}
    assert not any(c["examples"] for s in p["sheets"] for c in s["columns"] if c["how"] == "personal")


def test_template_headings_are_all_known():
    p = imports.preview(imports.template())
    used = [s for s in p["sheets"] if s["kind"]]
    assert len(used) == len(A.KINDS) and all(c["how"] in ("known", "personal") for s in used for c in s["columns"])
    assert p["errors"] and not p["ready"]                                # one example row is not a company


@pytest.fixture
def hotel(calm):
    return imports.load(imports.sample(), None, "Marina View Hotel", "test")


def test_agents_work_on_the_uploaded_company(hotel, runner):
    rid = runner.start("test", background=False)
    assert status(rid) == "WAITING_FOR_APPROVAL"
    assert db.one("SELECT headline h FROM workflow_runs WHERE id=%s", (rid,))["h"].startswith("Front Desk is short")
    decide(runner, db.one("SELECT * FROM approval_requests WHERE run_id=%s", (rid,)))
    out = db.one("SELECT * FROM learning_outcomes WHERE run_id=%s", (rid,))
    assert status(rid) == "COMPLETED" and out["predicted"]["coverage_affected"] > out["no_change"]["coverage_affected"] and out["measured"] is None
    plans = {p["kind"]: p["metrics"]["added_cost"] for p in db.q("SELECT kind,metrics FROM workforce_plans WHERE run_id=%s AND status IN ('valid','executed','approved','superseded')", (rid,))}
    assert db.one("SELECT metrics m FROM workforce_plans WHERE recommended")["m"]["added_cost"] == min(plans.values())       # cost decides


def test_no_names_or_phone_numbers_are_stored_unless_asked(hotel):
    cols = db.q("SELECT table_name t, column_name c FROM information_schema.columns WHERE table_schema='wfi' AND data_type IN ('text','jsonb') AND table_name NOT LIKE 'checkpoint%%'")
    for x in cols:
        assert not db.q(f"SELECT 1 FROM {x['t']} WHERE {x['c']}::text ~ 'Example[0-9]|0500000' LIMIT 1"), x
    imports.load(imports.sample(), None, "Hotel", "test", keep_names=True)
    assert db.one("SELECT code,display_name n FROM employees ORDER BY id LIMIT 1") == {"code": "MV-1001", "n": "Aisha Example1"}
    for x in cols:
        assert not db.q(f"SELECT 1 FROM {x['t']} WHERE {x['c']}::text ~ '0500000' LIMIT 1"), x


def test_daily_shift_shares_add_up(hotel):
    bad = db.q("SELECT team_id,work_date,sum(demand_share) s FROM shifts GROUP BY 1,2 HAVING abs(sum(demand_share)-1)>0.01")
    assert not bad


def edited(fn):
    wb = load_workbook(io.BytesIO(imports.sample()))
    fn(wb)
    f = io.BytesIO()
    wb.save(f)
    return f.getvalue()


def test_a_correction_is_used_and_remembered(calm):
    db.q("DELETE FROM import_aliases")
    raw = edited(lambda wb: wb["Daily Load"].cell(1, 3, "Zorblatt"))
    p = imports.preview(raw)
    assert not p["ready"] and any("Hours of work needed" in e for e in p["errors"])
    fix = {"Daily Load": {"columns": {"Zorblatt": "demand_hours"}}}
    assert imports.preview(raw, fix)["ready"]
    imports.load(raw, fix, "Hotel", "test")
    again = imports.preview(raw)
    c = next(c for s in again["sheets"] if s["name"] == "Daily Load" for c in s["columns"] if c["header"] == "Zorblatt")
    assert again["ready"] and c["how"] == "remembered"
    db.q("DELETE FROM import_aliases")


def test_ai_may_only_pick_a_field_whose_contents_fit(calm, monkeypatch):
    raw = edited(lambda wb: (wb["Daily Load"].cell(1, 3, "Zorblatt"), wb["Daily Load"].cell(1, 5, "Quux")))
    sent = []
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "_call", lambda p: sent.append(p) or {"match": {"Zorblatt": "demand_hours", "Quux": "drop_table", "Invented": "team"}})
    cols = {c["header"]: c for s in imports.preview(raw)["sheets"] if s["name"] == "Daily Load" for c in s["columns"]}
    assert cols["Zorblatt"]["how"] == "ai" and cols["Quux"]["field"] is None
    assert not any(x in " ".join(sent) for x in ("MV-10", "Example1", "Front Desk"))       # headings only, no data


def test_problems_are_explained(calm):
    dataset.clear("test")
    def no_next_week(wb):
        ws = wb["Duty Roster"]
        for row in ws.iter_rows(min_row=2):
            row[1].value = "01/01/2020"
    assert any("Add shifts for that week" in e for e in imports.preview(edited(no_next_week))["errors"])
    assert any("needs at least 35" in e for e in imports.preview(edited(lambda wb: wb["Daily Load"].delete_rows(2, 40)))["errors"])
    p = imports.preview(edited(lambda wb: wb.remove(wb["Duty Roster"])))
    assert p["ready"] and p["summary"]["still_needed"] == ["Shifts"]
    assert "Start with the list of employees" in " ".join(imports.preview(imports.sample(part="week"))["errors"])
    for junk in (b"hello", b"PK\x03\x04broken"):
        with pytest.raises(imports.BadFile):
            imports.preview(junk)
    wb = Workbook()
    f = io.BytesIO(); wb.save(f)
    with pytest.raises(imports.BadFile):
        imports.preview(f.getvalue())


def test_teams_without_skill_data_receive_nobody(calm, runner):
    imports.load(edited(lambda wb: wb.remove(wb["Competencies"])), None, "Hotel", "test")
    rid = runner.start("test", background=False)
    assert not db.q("SELECT 1 FROM plan_assignments WHERE action='reassign_shift'")
    assert status(rid) in ("WAITING_FOR_APPROVAL", "REQUIRES_INTERVENTION")


def test_upload_api(calm, runner, monkeypatch):
    monkeypatch.setattr(main, "runner", runner)
    c = TestClient(main.app)
    head = lambda r: {"Authorization": "Bearer " + c.post("/auth/sign-in", json={"role": r}).json()["token"]}
    m, v = head("manager"), head("viewer")
    f, g = (base64.b64encode(c.get(f"/company/example-{x}.xlsx", headers=m).content).decode() for x in ("people", "week"))
    assert c.post("/company/clear", json={}, headers=m).status_code == 200 and c.get("/state", headers=m).json()["stage"] == "empty"
    assert c.get("/forecast", headers=m).status_code == 409 and c.post("/runs", json={}, headers=m).status_code == 409
    assert c.post("/company/preview", json={"file": f}, headers=v).status_code == 403
    body = {"file": f, "organisation": "Marina View Hotel"}
    assert c.post("/company/load", json={**body, "confirmed": False}, headers=m).status_code == 422
    r = c.post("/company/load", json={**body, "confirmed": True, "keep_names": True}, headers=m).json()
    assert r["still_needed"] == ["Shifts", "Daily work"] and c.get("/state", headers=m).json()["stage"] == "setup"
    assert "people are set up" in c.get("/forecast", headers=m).json()["detail"] and c.post("/runs", json={}, headers=m).status_code == 409
    assert c.post("/company/load", json={**body, "file": g, "confirmed": True, "keep_names": True}, headers=m).json()["ready"]
    for p in ("/state", "/forecast", "/roster", "/graph", "/settings", "/attendance"):
        assert c.get(p, headers=m).status_code == 200, p
    assert c.get("/state", headers=m).json()["organisation"] == "Marina View Hotel"
    assert c.post("/company/preview", json={"file": "not base64!"}, headers=m).status_code == 422
