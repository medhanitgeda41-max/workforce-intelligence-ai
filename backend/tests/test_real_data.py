"""Files added one at a time, daily attendance lists, the forecast proof and the chatbot."""
import io
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook

from app import attendance as T, chat, context, dataset, db, forecasts, imports, llm
from app.engine.forecast import forecast
from .conftest import decide, status

MON = date(2027, 1, 4)
one = lambda sql, *a: db.one(sql, a)


@pytest.fixture
def setup(schema):
    db.q("UPDATE workflow_runs SET status='FAILED'")
    dataset.clear("test")
    return imports.load(imports.sample(MON, "people"), None, "Hotel", "test", True)


@pytest.fixture
def hotel(setup):
    return imports.load(imports.sample(MON, "week"), None, "Hotel", "test", True)


def book(rows):
    return [("attendance.xlsx", imports._book([("Sheet1", rows[0], rows[1:], None)]))]


def test_the_app_starts_empty(schema):
    db.q("UPDATE workflow_runs SET status='FAILED'")
    dataset.clear("test")
    assert one("SELECT count(*) n FROM employees")["n"] == 0
    with pytest.raises(context.NoData):
        forecasts.live()
    assert "No company data" in chat.answer("who works here?", [])["text"]


def test_structure_first_then_shifts_and_work(setup):
    assert not setup["ready"] and setup["still_needed"] == ["Shifts", "Daily work"] and setup["employees"] == 62
    r = imports.load(imports.sample(MON, "week"), None, "Hotel", "test", True)
    assert r["ready"] and r["employees"] == 62 and r["week_start"] == "2027-01-04"
    assert one("SELECT display_name n FROM employees WHERE code='MV-1001'")["n"] == "Aisha Example1"       # names from the first file are kept


def test_next_week_extends_the_history_and_checks_the_old_forecast(hotel):
    db.q("UPDATE operating_rules SET value=45 WHERE key='max_week_hours'")
    T.save(T.Sheet(team_id=1, work_date=MON, calendar_date=MON, department_check="match", confirmed=True, people=[T.Person(name="New Person", number="MV-9000", status="present")]), "t")
    said = {t["team"]: [x["hours"] for x in t["forecast"]] for t in forecasts.live()["teams"]}
    wb = load_workbook(io.BytesIO(imports.sample(MON + timedelta(days=7), "week")))
    ws = wb["Daily Load"]
    for n in range(ws.max_row, 1, -1):
        if (n - 2) % 70 < 56:
            ws.delete_rows(n)                                              # only the newest weeks, as in real life
    f = io.BytesIO(); wb.save(f)
    r = imports.load(f.getvalue(), None, "Hotel", "t", True)
    assert r["ready"] and r["checked_teams"] == 6 and r["week_start"] == "2027-01-11"
    k = one("SELECT * FROM forecast_checks WHERE team='Kitchen'")
    real = [x["d"] for x in db.q("SELECT demand_hours::float d FROM workload_records w JOIN teams t ON t.id=w.team_id WHERE t.name='Kitchen' AND work_date>=%s ORDER BY work_date", (MON,))]
    assert len(real) == 7 and float(k["error_pct"]) == forecasts.error(said["Kitchen"], real)
    assert one("SELECT value::float v FROM operating_rules WHERE key='max_week_hours'")["v"] == 45             # the manager's rules stay
    assert one("SELECT t.name FROM employees e JOIN teams t ON t.id=e.team_id WHERE e.code='MV-9000'")["name"] == "Front Desk"
    assert one("SELECT count(*) n FROM attendance_records")["n"] == 1                                           # and so does attendance


def test_another_company_replaces_everything(hotel):
    rows = [["Employee ID", "Team"]] + [[f"X{i}", "Shop" if i % 2 else "Store"] for i in range(10)]
    r = imports.load([("staff.xlsx", imports._book([("Employees", rows[0], rows[1:], None)]))], None, "Shop", "t")
    assert r["employees"] == 10 and not r["ready"] and one("SELECT count(*) n FROM workload_records")["n"] == 0


def test_last_weeks_shifts_are_repeated_when_next_week_has_none(setup):
    wb = load_workbook(io.BytesIO(imports.sample(MON, "week")))
    ws = wb["Duty Roster"]
    for row in ws.iter_rows(min_row=2):
        d, m, y = map(int, row[1].value.split("/"))
        if date(y, m, d) >= MON:
            row[0].value = None
    f = io.BytesIO(); wb.save(f)
    p = imports.preview(f.getvalue())
    assert p["ready"] and any("last week's shifts were repeated" in w for w in p["warnings"])


def test_a_single_team_can_be_planned(schema, runner):
    db.q("UPDATE workflow_runs SET status='FAILED'")
    dataset.clear("t")
    wb = load_workbook(io.BytesIO(imports.sample(MON)))
    for name, col in (("Staff List", 4), ("Daily Load", 1)):
        ws = wb[name]
        for n in range(ws.max_row, 1, -1):
            if str(ws.cell(n, col).value).lower().replace("-", "").replace(" ", "") not in ("frontdesk", "crew", "crewname"):
                ws.delete_rows(n)
    f = io.BytesIO(); wb.save(f)
    assert imports.load(f.getvalue(), None, "Desk", "t")["teams"] == 1
    assert status(runner.start("t", background=False)) in ("WAITING_FOR_APPROVAL", "REQUIRES_INTERVENTION")


def test_proof_hides_the_newest_week(hotel):
    f = forecasts.live()
    t = next(t for t in f["teams"] if t["team"] == "Housekeeping")
    h = next(h for h in forecasts.history().values() if h["name"] == "Housekeeping")
    again = forecast(h["hours"][:-7], [d.weekday() for d in h["dates"][:-7]], [d.weekday() for d in h["dates"][-7:]])
    assert [d["forecast"] for d in t["proof"]["days"]] == again["demand"] and [d["real"] for d in t["proof"]["days"]] == h["hours"][-7:]
    assert 0 < t["proof"]["error_pct"] < 15 and f["proof"]["real_total"] > 0
    assert forecasts.hidden_week({"hours": [1] * 40, "dates": [MON] * 40}) is None


def test_daily_list_is_matched_and_saved_per_team(hotel):
    f = book([["Staff No", "Employee Name", "Section", "Date", "Attendance", "In"], ["MV-1001", "", "", "03/01/2027", "P", "08:00"], ["", "Omar Example2", "", "03/01/2027", "Absent", ""],
              ["MV-1030", "", "", "03/01/2027", "", "07:55"], ["", "Nadia Newcomer", "Kitchen", "03/01/2027", "Late", "09:10"], ["", "Lost Person", "", "03/01/2027", "P", ""], ["MV-1005", "", "", "03/01/2027", "", ""]])
    r = T.read_file(f, date(2027, 1, 3))
    assert r["date_matches"] and r["without_status"] == 1 and len(r["left_out"]) == 1 and "Lost Person" in r["left_out"][0]
    assert [(p["team"], p["status"], bool(p["employee_id"])) for p in r["people"]] == [("Front Desk", "present", True), ("Front Desk", "absent", True), ("Housekeeping", "present", True), ("Kitchen", "late", False)]
    assert not T.read_file(f, date(2027, 1, 4))["date_matches"]
    people = [{k: p[k] for k in ("date", "team_id", "name", "number", "role", "status", "time_in", "time_out", "employee_id")} for p in r["people"]]
    with pytest.raises(T.BadPhoto, match="does not match"):
        T.save_rows(T.Rows(calendar_date=MON, confirmed=True, people=people), "t")
    out = T.save_rows(T.Rows(calendar_date=date(2027, 1, 3), confirmed=True, people=people), "t")
    assert out["sheets"] == 3 and out["people"] == 4 and [e["name"] for e in out["new_employees"]] == ["Nadia Newcomer"]
    assert one("SELECT rows FROM company_parts WHERE kind='employees'")["rows"][-1][0] == out["new_employees"][0]["code"]


def test_ready_made_sheet_can_be_filled_in_and_read(hotel):
    wb = load_workbook(io.BytesIO(T.blank_sheet(MON)))
    ws = wb.active
    assert ws.max_row == 64
    with pytest.raises(T.BadPhoto, match="Status"):
        T.read_file(T.blank_sheet(MON), MON)
    for n in range(3, 65):
        ws.cell(n, 5, "Present")
    f = io.BytesIO(); wb.save(f)
    r = T.read_file([("a.xlsx", f.getvalue())], MON)
    assert len(r["people"]) == 62 and r["date_matches"] and not r["left_out"]


def test_saved_absence_adds_spare_cover(hotel):
    before = {i: s["need"] for i, s in context.load()["slots"].items() if s["team"] == 1}
    ids = [e["id"] for e in db.q("SELECT id FROM employees WHERE team_id=1 ORDER BY id LIMIT 10")]
    for k in range(1, 4):
        T.save(T.Sheet(team_id=1, work_date=MON - timedelta(days=k), calendar_date=MON - timedelta(days=k), department_check="match", confirmed=True,
                       people=[T.Person(name=f"p{i}", employee_id=i, status="absent" if n == 0 else "present") for n, i in enumerate(ids)]), "t")
    c = context.load()
    assert c["absence"] == {1: {"marks": 30, "rate": .1}}
    assert all(s["need"] == pytest.approx(before[i] / .9, abs=.01) for i, s in c["slots"].items() if s["team"] == 1)


# ---------------------------------------------------------------- chatbot
def test_chat_answers_with_facts_without_an_ai(hotel):
    r = chat.answer("How many shifts is Front Desk missing next week?", [])
    assert r["mode"] == "facts" and "Front Desk needs" in r["text"]
    assert any("Aisha Example1 (MV-1001) works in Front Desk" in f for f in chat.sentence_facts("where does MV-1001 work?")[0])
    assert any("The people in Kitchen are:" in f for f in chat.sentence_facts("who works in the kitchen?")[0])
    assert any("the daily error was" in f for f in chat.sentence_facts("how accurate is the forecast?")[0])
    assert "No attendance" in " ".join(chat.sentence_facts("who was absent?")[0])


def test_chat_knows_the_plan_and_its_cost(hotel, runner):
    assert any("not made a shift plan" in f for f in chat.sentence_facts("what does the plan cost")[0])
    rid = runner.start("t", background=False)
    decide(runner, one("SELECT * FROM approval_requests WHERE run_id=%s", rid))
    facts = " ".join(chat.sentence_facts("what does the plan cost?")[0])
    assert "was approved and is in the roster" in facts and "adds AED" in facts and "In the plan," in facts


def test_chat_drops_invented_or_swapped_numbers(hotel, monkeypatch):
    monkeypatch.setattr(llm, "configured", lambda: True)
    say = lambda t: monkeypatch.setattr(llm, "_call", lambda p: {"text": t})
    t = {x["team"]: x for x in forecasts.live()["teams"]}
    say(f"Front Desk is missing {t['Front Desk']['missing_shifts']} shifts.")
    assert chat.answer("What about Front Desk and Kitchen?", [])["mode"] == "ai"
    say(f"Kitchen is missing {t['Front Desk']['missing_shifts']} shifts.")
    assert chat.answer("What about Front Desk and Kitchen?", [])["mode"] == "facts"
    say("You will save AED 98765.")
    assert "98765" not in chat.answer("What about Front Desk?", [])["text"]


def test_chat_follows_the_topic_in_english_and_arabic(hotel):
    before = [{"role": "user", "text": "Who works in the kitchen?"}, {"role": "assistant", "text": "..."}]
    assert any("the daily error was" in f for f in chat.answer("ما مدى دقة التوقعات؟", before)["facts"])           # its own topic
    assert not any("The people in Kitchen" in f for f in chat.answer("How accurate is the forecast?", before)["facts"])
    assert any("The people in Kitchen" in f for f in chat.answer("and the concierge?", before)["facts"])              # a follow-up


def test_chat_can_say_how_busy_a_team_will_be(hotel):
    assert any("Kitchen is forecast" in f and "about as busy as last week" in f for f in chat.sentence_facts("Is the kitchen busy next week?")[0])
    assert (chat.compared(120, 100), chat.compared(80, 100)) == ("busier than last week", "quieter than last week")


def test_chat_waits_once_for_the_free_limit(monkeypatch):
    import httpx
    calls = []
    def call(p):
        calls.append(p)
        if len(calls) == 1:
            raise httpx.HTTPStatusError("busy", request=httpx.Request("POST", "http://x"), response=httpx.Response(429, headers={"retry-after": "2"}))
        return {"text": "ok"}
    monkeypatch.setattr(llm, "_call", call)
    monkeypatch.setattr(llm.time, "sleep", lambda s: calls.append(s))
    assert llm.call_patiently("hi") == {"text": "ok"} and calls == ["hi", 2.3, "hi"]
