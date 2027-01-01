"""Loads one company's own Excel or CSV files.

The file is read in memory and never kept. Contact details and other personal columns are left out.
Names are stored only when the uploader asks for it; staff numbers identify people otherwise.
A company can add its files one at a time: first who works where, then shifts and daily work.
"""
from __future__ import annotations
import csv
import io
import zipfile
from collections import Counter, defaultdict
from datetime import date, time, timedelta

import numpy as np

from . import aliases as A, dataset, db, forecasts, llm
from .engine.metrics import PRODUCTIVE_SHARE as P, START_HOUR

MAX_BYTES, MAX_UNPACKED, MAX_ROWS, MAX_PEOPLE, MAX_TEAMS, MIN_DAYS, MAX_DAYS = 4_000_000, 60_000_000, 40_000, 400, 40, 35, 365
DEFAULT_RATE = 50.0


class BadFile(ValueError):
    pass


# ---------------------------------------------------------------- reading
def read_csv(data: bytes, name: str) -> list[dict]:
    for enc in ("utf-8-sig", "cp1256" if b"\xc7" in data else "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise BadFile(f"'{name}' is not a readable CSV file. Save it as CSV UTF-8 and try again.")
    try:
        dialect = csv.Sniffer().sniff(text[:4000], ",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]


def read_sheets(data: bytes | list[tuple[str, bytes]]) -> list[dict]:
    """One Excel file, or several Excel and CSV files that together describe one company."""
    files = [("file.xlsx", data)] if isinstance(data, bytes) else data
    if sum(len(b) for _, b in files) > MAX_BYTES:
        raise BadFile("The files are larger than 4 MB together. Send fewer weeks of history.")
    out: list[dict] = []
    for name, raw in files:
        if name.lower().endswith((".csv", ".tsv", ".txt")):
            rows = read_csv(raw, name)
            if len(rows) > MAX_ROWS:
                raise BadFile(f"'{name}' has more than {MAX_ROWS:,} rows.")
            new = [t for t in [_table(name.rsplit(".", 1)[0][:60], rows)] if t]
        else:
            new = _read_excel(raw)
        for t in new:
            while t["name"] in {o["name"] for o in out}:
                t["name"] += " (2)"
            out.append(t)
    if not out:
        raise BadFile("No table was found in this file.")
    return out[:15]


def _table(title: str, rows: list[list]) -> dict | None:
    # The heading row is the fullest of the first rows, so a title above the table does no harm.
    head = max(range(min(10, len(rows))), key=lambda i: (sum(isinstance(c, str) and bool(c.strip()) for c in rows[i]), -i), default=None)
    if head is None or sum(not A.blank(c) for c in rows[head]) < 2:
        return None
    cols = [j for j, c in enumerate(rows[head]) if not A.blank(c)]
    body = [(head + 2 + k, [r[j] if j < len(r) else None for j in cols]) for k, r in enumerate(rows[head + 1:]) if any(not A.blank(c) for c in r)]
    return {"name": title, "headers": [str(rows[head][j]).strip()[:80] for j in cols], "rows": body}


def _read_excel(data: bytes) -> list[dict]:
    from openpyxl import load_workbook             # loaded on first use: it is slow to import
    if len(data) > MAX_BYTES:
        raise BadFile("The file is larger than 4 MB. Send fewer weeks of history.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise BadFile("The file is too large when opened.")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except BadFile:
        raise
    except Exception:
        raise BadFile("This is not a readable Excel file. Save it as .xlsx and try again.") from None
    out = []
    for ws in book.worksheets[:15]:
        rows = []
        for i, r in enumerate(ws.iter_rows(values_only=True, max_col=40)):
            if i > MAX_ROWS:
                raise BadFile(f"The sheet '{ws.title}' has more than {MAX_ROWS:,} rows.")
            rows.append(list(r))
        if t := _table(ws.title, rows):
            out.append(t)
    return out


def remembered() -> dict[str, dict[str, str]]:
    out: dict = defaultdict(dict)
    for r in db.q("SELECT kind,alias,field FROM import_aliases"):
        out[r["kind"]][r["alias"]] = r["field"]
    return out


def recognise(sheets: list[dict], fixed: dict | None = None, use_ai=True) -> list[dict]:
    """Decide what every sheet and column is. `fixed` holds a person's corrections and always wins."""
    fixed, memory, out = fixed or {}, remembered(), []
    for s in sheets:
        cols = [[r[1][j] for r in s["rows"][:60]] for j in range(len(s["headers"]))]
        choice = fixed.get(s["name"], {})
        kind, sure = A.sheet_kind(s["name"], s["headers"], cols, memory)
        if "kind" in choice:
            kind = choice["kind"] if choice["kind"] in A.KINDS else None
        columns = A.match_columns(kind, s["headers"], cols, memory.get(kind, {})) if kind else [{"header": h, "field": None, "how": "personal" if A.is_personal(h) else "none", "confidence": 0.0} for h in s["headers"]]
        if kind and "columns" not in choice and use_ai:
            taken = {c["field"] for c in columns}
            free = {f: v["label"] for f, v in A.KINDS[kind]["fields"].items() if f not in taken}
            todo = {c["header"]: j for j, c in enumerate(columns) if c["how"] == "none"}
            for h, f in (llm.match_headings(A.KINDS[kind]["label"], list(todo), free) if free and todo else {}).items():
                if h in todo and f in free and (A.fits(A.KINDS[kind]["fields"][f]["type"], cols[todo[h]]) or 0) >= .6:
                    columns[todo[h]].update(field=f, how="ai", confidence=.7)
                    free.pop(f)
        for c in columns:
            if c["header"] in choice.get("columns", {}):
                f = choice["columns"][c["header"]]
                if f != c["field"]:
                    if f:
                        for other in columns:
                            if other["field"] == f:
                                other.update(field=None, how="none", confidence=0.0)
                    c.update(field=f if kind and f in A.KINDS[kind]["fields"] else None, how="you" if f else "none", confidence=1.0 if f else 0.0)
        out.append({"name": s["name"], "kind": kind, "confidence": round(sure, 2), "rows": len(s["rows"]), "columns": columns,
                    "missing": [v["label"] for f, v in A.KINDS[kind]["fields"].items() if v["required"] and f not in {c["field"] for c in columns}] if kind else []})
    # When two sheets look like the same thing, keep the surer one.
    best: dict = {}
    for o in sorted(out, key=lambda o: (not o["missing"], o["confidence"], o["rows"]), reverse=True):
        if o["kind"] and o["kind"] in best and "kind" not in fixed.get(o["name"], {}):
            o["kind"], o["missing"] = None, []
        elif o["kind"]:
            best[o["kind"]] = o
    return out


# ---------------------------------------------------------------- checking and converting
class Problems:
    def __init__(self):
        self.errors, self.missing, self._warn = [], [], Counter()

    def error(self, text):
        if text not in self.errors:
            self.errors.append(text)

    def warn(self, text, n=1):
        self._warn[text] += n

    @property
    def warnings(self):
        return [f"{t} ({n} rows)" if n > 1 else t for t, n in self._warn.items()]


NAME_COLUMNS = ("name", "full name", "employee name", "staff name", "الاسم", "اسم الموظف")


def person_names(p: dict | None, by_name: dict) -> dict[int, str]:
    """Row number -> name as written. Used only when the uploader asks to keep names."""
    if not p:
        return {}
    at = {A.norm(c["header"]): j for j, c in enumerate(p["columns"]) if c["how"] == "personal"}
    cols = next(([at[A.norm(n)]] for n in NAME_COLUMNS if A.norm(n) in at), None) or [at[n] for n in ("first name", "last name", "surname", "family name") if n in at][:2]
    return {no: " ".join(str(r[j]).strip() for j in cols if not A.blank(r[j]))[:60] for no, r in by_name[p["name"]]["rows"]} if cols else {}


def convert(sheets: list[dict], plan: list[dict]) -> tuple[dict, Problems, dict]:
    """Turns the recognised file into clean records. Nothing is guessed silently: every gap is reported."""
    bad, by_name = Problems(), {s["name"]: s for s in sheets}
    use = {}
    for p in plan:
        if p["kind"]:
            if p["kind"] in use:
                bad.error(f"Two sheets are marked as {A.KINDS[p['kind']]['label']}. Choose one.")
            use[p["kind"]] = p
    for k, v in A.KINDS.items():
        if v["required"] and k not in use:
            bad.missing.append(k)
    for p in use.values():
        for m in p["missing"]:
            bad.error(f"Sheet '{p['name']}' needs a column for '{m}'.")

    def table(kind):
        p = use.get(kind)
        if not p or p["missing"]:
            return
        at = {c["field"]: j for j, c in enumerate(p["columns"]) if c["field"]}
        rows = by_name[p["name"]]["rows"]
        dates = {f: A.date_parser([r[1][j] for r in rows]) for f, j in at.items() if A.KINDS[kind]["fields"][f]["type"] == "date"}
        for no, r in rows:
            yield no, {f: dates[f](r[j]) if f in dates else r[j] for f, j in at.items()}

    teams, depts, skills = A.Names(), A.Names(), A.Names()
    people, team_dept = {}, {}
    called = person_names(use.get("employees"), by_name)
    for no, r in table("employees") or ():
        i = A.to_id(r["employee_id"])
        t = teams.find(r["team"], True)
        if not i or not t:
            bad.warn("Employees without an ID or a team were left out")
            continue
        if i in people:
            bad.warn("Employee IDs that appear twice: the first row was kept")
            continue
        d = depts.find(r.get("department"), True) or t
        team_dept.setdefault(t, Counter())[d] += 1
        rate = A.to_number(r.get("hourly_rate"))
        people[i] = {"team": t, "role": str(r.get("role") or "Team member").strip()[:60], "rate": rate if rate and 0 < rate < 5000 else None, "extra": A.to_bool(r.get("open_to_extra")) or False, "skills": {}, "name": called.get(no)}
    if people and not 5 <= len(people) <= MAX_PEOPLE:
        bad.error(f"This server handles 5 to {MAX_PEOPLE} employees; this file has {len(people)}.")
    if len(team_dept) > MAX_TEAMS:
        bad.error(f"This server handles up to {MAX_TEAMS} teams; this file has {len(team_dept)}.")
    no_rate = sum(p["rate"] is None for p in people.values())
    if no_rate:
        bad.warn(f"{no_rate} people have no hourly pay. {'The average of the others' if no_rate < len(people) else f'A placeholder of {DEFAULT_RATE:.0f} AED'} is used, so costs are rough")
    if people and not any(p["extra"] for p in people.values()):
        bad.warn("Nobody is marked as open to extra shifts, so plans will only move people between teams")

    def person(v, what):
        i = A.to_id(v)
        if i in people:
            return i
        bad.warn(f"{what}: unknown employee ID, rows left out")

    def team(v, what):
        t = teams.find(v, False)
        if not t:
            bad.warn(f"{what}: unknown team '{str(v)[:40]}', rows left out")
        return t

    certified = set()
    for no, r in table("skills") or ():
        i, s = person(r["employee_id"], "Skills"), skills.find(r["skill"], True)
        if i and s:
            lv, c = A.to_level(r.get("level")), A.to_bool(r.get("certified")) or False
            old = people[i]["skills"].get(s, (0, False))
            people[i]["skills"][s] = (max(old[0], lv if lv else 3), old[1] or c)
            if c:
                certified.add(s)

    work = defaultdict(dict)
    for no, r in table("workload") or ():
        t, n = team(r["team"], "Daily work"), A.to_number(r["demand_hours"])
        if t and (r["date"] is None or n is None or n < 0):
            bad.warn("Daily work: rows without a valid date or hours were left out")
        elif t:
            o = work[t].setdefault(r["date"], [0.0, 0.0, 0.0])
            o[0] += n
            o[1] += max(0, A.to_number(r.get("backlog_hours")) or 0)
            o[2] += max(0, A.to_number(r.get("overtime_hours")) or 0)
    last = max((d for w in work.values() for d in w), default=None)
    anchor = last + timedelta(days=1) if last else None
    if last:
        for t in team_dept:
            if t not in work:
                bad.error(f"There is no daily work for the team '{t}'.")
            elif (last - min(work[t])).days + 1 < MIN_DAYS:
                bad.error(f"'{t}' has {(last - min(work[t])).days + 1} days of daily work. The forecast needs at least {MIN_DAYS}.")
            elif max(work[t]) < last - timedelta(days=7):
                bad.error(f"The daily work of '{t}' stops on {max(work[t])}, long before the other teams.")

    away = []
    for no, r in table("absences") or ():
        i = person(r["employee_id"], "Time away")
        if i and r["start"]:
            e = r.get("end") or r["start"]
            if e < r["start"] or (e - r["start"]).days > 400:
                bad.warn("Time away: rows whose end is before the start were left out")
            else:
                away.append((i, r["start"], e))

    roster, unknown_shift = {}, Counter()
    for no, r in table("roster") or ():
        i = person(r["employee_id"], "Shifts")
        if not i or not r["date"]:
            continue
        s = A.to_shift(r.get("shift")) if not A.blank(r.get("shift")) else "Morning"
        if A.norm(r.get("shift")) in ("off", "day off", "rest", "leave", "holiday", "o", "إجازة"):
            continue
        if not s:
            unknown_shift[str(r["shift"])[:30]] += 1
            continue
        if any(a == i and x <= r["date"] <= y for a, x, y in away) and anchor and r["date"] >= anchor:
            bad.warn("Shifts during a person's time away were removed")
            continue
        if (i, r["date"]) in roster:
            bad.warn("People with two shifts on one day: the first was kept")
            continue
        roster[i, r["date"]] = s
    for s, n in unknown_shift.items():
        bad.warn(f"Shift '{s}' is not morning, afternoon or night, rows left out", n)
    if anchor and roster:
        week = [k for k in roster if anchor <= k[1] < anchor + timedelta(days=7)]
        if not week:
            # No roster for next week yet: start from last week's pattern and let the planner improve it.
            for (i, day), s in list(roster.items()):
                new = day + timedelta(days=7)
                if anchor - timedelta(days=7) <= day < anchor and not any(a == i and x <= new <= y for a, x, y in away):
                    roster[i, new] = s
            week = [k for k in roster if anchor <= k[1] < anchor + timedelta(days=7)]
            if week:
                bad.warn("No shifts are listed for next week, so last week's shifts were repeated as the starting point")
        if not week:
            bad.error(f"Daily work ends on {last:%d %b %Y}, so the week to plan starts on {anchor:%d %b %Y}. Add shifts for that week or for the week before it.")
        else:
            missing = [t for t in team_dept if not any(people[i]["team"] == t for i, _ in week)]
            if missing:
                bad.error(f"No shifts are listed next week for {', '.join(missing[:4])}.")
    elif use.get("roster") and not use["roster"]["missing"] and people and not roster:
        bad.error("No usable shift was found. Check that the employee IDs match the Employees sheet.")

    todo = []
    for no, r in table("tasks") or ():
        t = team(r["team"], "Open tasks")
        if t and not A.blank(r["title"]):
            need = skills.find(r.get("skill"), False)
            if not A.blank(r.get("skill")) and not need:
                bad.warn(f"Open tasks: nobody has the skill '{str(r['skill'])[:40]}'")
                need = skills.find(r["skill"], True)
            c = A.to_bool(r.get("certified")) or False
            if c and need:
                certified.add(need)
            h = A.to_number(r.get("est_hours"))
            o = A.to_id(r.get("employee_id"))
            todo.append({"team": t, "title": str(r["title"]).strip()[:100], "hours": h if h and 0 < h < 1000 else 3.0, "due": r.get("due"), "priority": A.pick(r.get("priority"), A.PRIORITY) or "Medium", "skill": need, "certified": bool(c and need), "owner": o if o in people else None})
    if len(todo) > 5000:
        bad.error("This server handles up to 5,000 open tasks.")
    budget = {}
    for no, r in table("budgets") or ():
        d, n = depts.find(r["department"], False), A.to_number(r["weekly_budget"])
        if d and n and n > 0:
            budget[d] = n
    data = {"people": people, "team_dept": {t: c.most_common(1)[0][0] for t, c in team_dept.items()}, "work": work, "roster": roster, "away": away, "tasks": todo, "budget": budget, "certified": certified, "anchor": anchor}
    same = [{"kind": k, **m} for k, n in (("team", teams), ("department", depts), ("skill", skills)) for m in n.merged.values()]
    return data, bad, same


# ---------------------------------------------------------------- files added one at a time
KEYS = {"roster": ("employee_id", "date"), "workload": ("team", "date"), "absences": ("employee_id", "start")}     # new rows are added to the old ones; other kinds are replaced


def extract(sheets: list[dict], plan: list[dict], keep_names: bool) -> dict[str, dict]:
    """The recognised columns of an upload as plain rows. Columns nobody chose, and personal ones, stop here."""
    by, out = {s["name"]: s for s in sheets}, {}
    for p in plan:
        if not p["kind"] or p["missing"]:
            continue
        spec, rows = A.KINDS[p["kind"]]["fields"], by[p["name"]]["rows"]
        cols = [(c["field"], j) for j, c in enumerate(p["columns"]) if c["field"]]
        parse = {f: A.date_parser([r[1][j] for r in rows]) for f, j in cols if spec[f]["type"] == "date"}
        names = person_names(p, by) if p["kind"] == "employees" and keep_names else {}
        body = []
        for no, r in rows:
            v = [parse[f](r[j]) if f in parse else A.to_id(r[j]) if f == "employee_id" else r[j] for f, j in cols]
            body.append([x.isoformat() if isinstance(x, (date, time)) else x if x is None or isinstance(x, (str, int, float, bool)) else str(x) for x in v] + ([names.get(no)] if names else []))
        out[p["kind"]] = {"fields": [f for f, _ in cols] + (["name"] if names else []), "rows": body}
    return out


def stored(conn=None) -> dict[str, dict]:
    return {r["kind"]: {"fields": r["fields"], "rows": r["rows"]} for r in db.q("SELECT kind,fields,rows FROM company_parts", conn=conn)}


def combine(old: dict, new: dict) -> tuple[dict, bool]:
    """-> (all rows, is this the same company?). A staff list that shares few people with the stored one starts a new company."""
    ids = lambda p: {r[p["fields"].index("employee_id")] for r in p["rows"]}
    if "employees" in old and "employees" in new:
        a, b = ids(old["employees"]), ids(new["employees"])
        if len(a & b) < .5 * min(len(a), len(b)):
            return new, False
    out = {**old, **new}
    for k in KEYS.keys() & old.keys() & new.keys():
        fields, rows = list(dict.fromkeys(old[k]["fields"] + new[k]["fields"])), []
        key = lambda f, r: tuple(A.norm(r[f.index(x)]) if x == "team" else r[f.index(x)] for x in KEYS[k])
        fresh = {key(new[k]["fields"], r) for r in new[k]["rows"]}
        for p, body in ((old[k], [r for r in old[k]["rows"] if key(old[k]["fields"], r) not in fresh]), (new[k], new[k]["rows"])):
            rows += [[r[p["fields"].index(f)] if f in p["fields"] else None for f in fields] for r in body]
        out[k] = {"fields": fields, "rows": rows}
    return out, True


def as_sheets(parts: dict) -> tuple[list[dict], list[dict]]:
    sheets, plan = [], []
    for k, p in parts.items():
        spec = A.KINDS[k]["fields"]
        days = [j for j, f in enumerate(p["fields"]) if f in spec and spec[f]["type"] == "date"]
        label = A.KINDS[k]["label"]
        rows = [(n + 2, [date.fromisoformat(v) if j in days and v else v for j, v in enumerate(r)]) for n, r in enumerate(p["rows"])]
        sheets.append({"name": label, "headers": p["fields"], "rows": rows})
        plan.append({"name": label, "kind": k, "missing": [], "columns": [{"header": "Name", "field": None, "how": "personal"} if f == "name" else {"header": spec[f]["label"], "field": f, "how": "known"} for f in p["fields"]]})
    return sheets, plan


def understand(raw, fixed, keep_names):
    sheets = read_sheets(raw)
    plan = recognise(sheets, fixed)
    parts, same_company = combine(stored(), extract(sheets, plan, keep_names))
    d, bad, same = convert(*as_sheets(parts))
    used = Counter(p["kind"] for p in plan if p["kind"])
    for k, n in used.items():
        if n > 1:
            bad.error(f"Two sheets are marked as {A.KINDS[k]['label']}. Choose one.")
    for p in plan:
        for m in p["missing"]:
            bad.error(f"Sheet '{p['name']}' needs a column for '{m}'.")
    if not used:
        bad.error("Nothing in this file was recognised. Use the template, or choose what each sheet holds.")
    elif "employees" in bad.missing:
        bad.error("Start with the list of employees: who works in which team.")
    return sheets, plan, parts, same_company, d, bad, same


def status_of(d: dict, bad: Problems) -> dict:
    days = [x for w in d["work"].values() for x in w]
    return {"employees": len(d["people"]), "teams": len(d["team_dept"]), "departments": len(set(d["team_dept"].values())), "shifts": len(d["roster"]), "days_of_work": (max(days) - min(days)).days + 1 if days else 0, "open_tasks": len(d["tasks"]),
            "week_start": d["anchor"].isoformat() if d["anchor"] else None, "still_needed": [A.KINDS[k]["label"] for k in bad.missing]}


def preview(raw: bytes | list, fixed: dict | None = None) -> dict:
    sheets, plan, parts, same_company, data, bad, same = understand(raw, fixed, True)
    for p in plan:
        by = next(s for s in sheets if s["name"] == p["name"])
        for j, c in enumerate(p["columns"]):
            vals = [str(r[1][j])[:30] for r in by["rows"][:40] if not A.blank(r[1][j])]
            c["examples"] = [] if c["how"] == "personal" else list(dict.fromkeys(v.removesuffix(" 00:00:00") for v in vals))[:3]
    return {"sheets": plan, "same_names": same, "errors": bad.errors, "warnings": bad.warnings, "ready": not bad.errors, "new_company": not same_company, "has_names": any(p["name"] for p in data["people"].values()),
            "summary": status_of(data, bad),
            "fields": {k: {"label": v["label"], "required": v["required"], "fields": {f: {"label": s["label"], "required": s["required"]} for f, s in v["fields"].items()}} for k, v in A.KINDS.items()}, "ai": llm.configured()}


# ---------------------------------------------------------------- loading
def attendance_rows(conn) -> list[dict]:
    return db.q("SELECT s.id,t.name team,s.work_date,s.calendar_date,s.date_check,s.department_check,s.created_by,s.created_at,e.code,r.status,r.time_in,r.time_out FROM attendance_sheets s JOIN teams t ON t.id=s.team_id "
                "JOIN attendance_records r ON r.sheet_id=s.id JOIN employees e ON e.id=r.employee_id ORDER BY s.id,r.id", conn=conn)


def restore_attendance(conn, rows: list[dict]):
    """Daily attendance outlives a new upload for everyone who is still in the company."""
    team = {r["name"].casefold(): r["id"] for r in conn.execute("SELECT id,name FROM teams").fetchall()}
    emp, sheet = {r["code"]: r["id"] for r in conn.execute("SELECT id,code FROM employees").fetchall()}, {}
    for r in rows:
        if r["code"] not in emp or r["team"].casefold() not in team:
            continue
        if r["id"] not in sheet:
            sheet[r["id"]] = conn.execute("INSERT INTO attendance_sheets(team_id,work_date,calendar_date,date_check,department_check,created_by,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                                          (team[r["team"].casefold()], *(r[k] for k in ("work_date", "calendar_date", "date_check", "department_check", "created_by", "created_at")))).fetchone()["id"]
        conn.execute("INSERT INTO attendance_records(sheet_id,employee_id,status,time_in,time_out) VALUES (%s,%s,%s,%s,%s)", (sheet[r["id"]], emp[r["code"]], r["status"], r["time_in"], r["time_out"]))


def load(raw: bytes | list, fixed: dict | None, org: str, actor: str, keep_names: bool = False) -> dict:
    sheets, plan, parts, same_company, d, bad, same = understand(raw, fixed, keep_names)
    if bad.errors:
        raise BadFile(bad.errors[0])
    ready = not bad.missing                          # without shifts or daily work, only the people are set up
    anchor = d["anchor"] or coming_monday()
    dept_id = {n: i + 1 for i, n in enumerate(dict.fromkeys(d["team_dept"].values()))}
    team_id = {n: i + 1 for i, n in enumerate(d["team_dept"])}
    order = sorted(d["people"], key=lambda i: (team_id[d["people"][i]["team"]], i))
    emp_id = {i: n + 1 for n, i in enumerate(order)}
    code = {i: i for i in order}
    rates = [p["rate"] for p in d["people"].values() if p["rate"]]
    usual = round(sum(rates) / len(rates), 2) if rates else DEFAULT_RATE
    names = dict.fromkeys([s for p in d["people"].values() for s in p["skills"]] + [t["skill"] for t in d["tasks"] if t["skill"]])
    skill_id = {s: i + 1 for i, s in enumerate(names)}

    # What a helper needs before covering a team: the skills most of that team has.
    needs, generic = [], []
    for t, tid in team_id.items():
        crew = [p for p in d["people"].values() if p["team"] == t]
        have = Counter(s for p in crew for s, (lv, _) in p["skills"].items() if lv >= 2)
        core = [s for s, n in have.most_common(2) if n >= .6 * len(crew)]
        needs += [(tid, skill_id[s], 2) for s in core]
        if not core:
            generic.append(t)
    notes = list(bad.warnings)
    if generic:
        # Without skill data nobody may be moved in: an impossible requirement is safer than none.
        skill_id["Team-specific training"] = len(skill_id) + 1
        needs += [(team_id[t], skill_id["Team-specific training"], 1) for t in generic]
        notes.append(f"No shared skill is recorded for {', '.join(generic[:4])}{' and others' if len(generic) > 4 else ''}, so nobody from another team can cover there")

    workload, slots, shares = [], {}, {}
    if ready:
        first = max(min(x for w in d["work"].values() for x in w), anchor - timedelta(days=MAX_DAYS))
        days = [first + timedelta(days=i) for i in range((anchor - first).days)]
        on = defaultdict(Counter)
        for (i, day), s in d["roster"].items():
            on[d["people"][i]["team"], day][s] += 1
        gaps = 0
        for t, tid in team_id.items():
            w = d["work"][t]
            open_days = {k for k in range(7) if sum(w.get(x, [0])[0] > 0 for x in days if x.weekday() == k) >= .3 * max(1, sum(x.weekday() == k for x in days))}
            usual_day = {k: float(np.median([w[x][0] for x in w if x.weekday() == k] or [0])) for k in range(7)}
            for x in days:
                if x in w:
                    dem, back, ot = w[x]
                else:                               # a forgotten day is filled with that weekday's median, and reported
                    dem, back, ot = (usual_day[x.weekday()], 0.0, 0.0) if x.weekday() in open_days else (0.0, 0.0, 0.0)
                    gaps += x.weekday() in open_days
                heads = sum(on[t, x].values())
                workload.append((tid, x, round(dem, 2), round(heads * 8 * P if heads else dem, 2), round(dem, 2), round(back, 2), round(ot, 2), "history", ""))
        if gaps:
            notes.append(f"{gaps} missing days of work were filled with the usual value for that weekday")

        window = [anchor + timedelta(days=i) for i in range(-28, 7)]
        for t in team_id:
            c = Counter()
            for x in window:
                c += on[t, x]
            tot = sum(c.values())
            shares[t] = {s: n / tot for s, n in c.items() if n >= .05 * tot}
            busy = {x.weekday() for x in window if sum(on[t, x].values())}
            for x in window:
                for s in set(on[t, x]) | (set(shares[t]) if x >= anchor and x.weekday() in busy else set()):
                    slots[t, x, s] = len(slots) + 1

    def shift_rows():
        for (t, x, s), sid in slots.items():
            # Shares on one day always add up to 1, so no work disappears when a shift type is not run that day.
            day = {k: shares[t].get(k, .05) for k in START_HOUR if (t, x, k) in slots}
            yield sid, team_id[t], x, s, START_HOUR[s], 8, round(day[s] / sum(day.values()), 3)

    with db.tx() as conn:
        dataset.lock_free(conn)
        if same_company:
            checked, seen = forecasts.compare(d["work"], conn), attendance_rows(conn)
        else:
            checked, seen = 0, []
            conn.execute("TRUNCATE forecast_checks")
        limits = {r["key"]: r["value"] for r in db.q("SELECT key,value FROM operating_rules", conn=conn)} if same_company else {}
        dataset.empty(conn)
        put = lambda table, cols, rows: dataset._copy(conn, table, cols.split(), rows)
        put("departments", "id code name weekly_budget", [(i, f"D{i:02d}", n, d["budget"].get(n)) for n, i in dept_id.items()])
        put("teams", "id code name department_id", [(i, f"T{i:02d}", n, dept_id[d["team_dept"][n]]) for n, i in team_id.items()])
        put("skills", "id code name specialist", [(i, f"S{i:03d}", n, n in d["certified"]) for n, i in skill_id.items()])
        put("team_requirements", "team_id skill_id min_level", needs)
        put("employees", dataset.COLS["employees"], [(emp_id[i], code[i], p["name"] or i, team_id[p["team"]], p["role"], p["rate"] or usual, 40, 1, p["extra"], True) for i, p in d["people"].items()])
        put("employee_skills", dataset.COLS["employee_skills"], [(emp_id[i], skill_id[s], lv, c) for i, p in d["people"].items() for s, (lv, c) in p["skills"].items() if lv >= 1])
        put("availability", dataset.COLS["availability"], [(n, k, True) for n in emp_id.values() for k in range(7)])
        put("shifts", dataset.COLS["shifts"], shift_rows())
        put("shift_assignments", dataset.COLS["shift_assignments"], [(emp_id[i], x, slots[d["people"][i]["team"], x, s], "roster", False) for (i, x), s in d["roster"].items() if (d["people"][i]["team"], x, s) in slots])
        put("absence_records", dataset.COLS["absence_records"], [(emp_id[i], a, b, "Planned leave", "history") for i, a, b in d["away"]])
        put("workload_records", dataset.COLS["workload_records"], workload)
        put("tasks", dataset.COLS["tasks"], [(n, f"TSK-{n:04d}", t["title"], team_id[t["team"]], None, t["priority"], 3, t["hours"], "in_progress" if t["owner"] else "open", emp_id.get(t["owner"]), anchor - timedelta(days=1), max(t["due"], anchor - timedelta(days=60)) if t["due"] else anchor + timedelta(days=7), None, "history")
                                          for n, t in enumerate(d["tasks"], 1)])
        put("task_requirements", dataset.COLS["task_requirements"], [(n, skill_id[t["skill"]], 3 if t["certified"] else 2, t["certified"]) for n, t in enumerate(d["tasks"], 1) if t["skill"]])
        put("operating_rules", "key label value unit min_value max_value", [(k, label, limits.get(k, v), *rest) for k, label, v, *rest in dataset.RULES])
        put("planning_assumptions", "key label value", dataset.ASSUMPTIONS + [(f"demand_bias:D{i:02d}", f"Forecast correction for {n}", 1.0) for n, i in dept_id.items()])
        conn.execute("INSERT INTO demo_state(id,anchor_date,mode,org_name,notes) VALUES (1,%s,%s,%s,%s)", (anchor, "uploaded" if ready else "setup", org, db.J(notes)))
        conn.execute("DELETE FROM company_parts")
        for k, p in parts.items():
            if ready and k in KEYS:                  # old rows the planner no longer reads are dropped
                day, keep = p["fields"].index(KEYS[k][1]), (anchor - timedelta(days=60 if k == "roster" else MAX_DAYS)).isoformat()
                p["rows"] = [r for r in p["rows"] if r[day] and r[day] >= keep]
            conn.execute("INSERT INTO company_parts(kind,fields,rows) VALUES (%s,%s,%s)", (k, db.J(p["fields"]), db.J(p["rows"])))
        restore_attendance(conn, seen)
        # Remember the headings a person had to correct. Built-in names always win over these.
        for p in plan:
            for c in p["columns"]:
                if c["how"] == "you" and c["field"]:
                    conn.execute("INSERT INTO import_aliases(kind,alias,field) VALUES (%s,%s,%s) ON CONFLICT (kind,alias) DO UPDATE SET field=EXCLUDED.field,times=import_aliases.times+1,updated_at=now()", (p["kind"], A.norm(c["header"])[:120], c["field"]))
        db.audit(actor, "company.loaded", detail={"employees": len(d["people"]), "teams": len(team_id), "shifts": len(d["roster"])}, conn=conn)
    from .graph_store import graph
    graph().rebuild_base()
    return {"organisation": org, "employees": len(d["people"]), "teams": len(team_id), "week_start": anchor.isoformat(), "notes": notes, "same_names": same, "checked_teams": checked, "ready": ready, "still_needed": [A.KINDS[k]["label"] for k in bad.missing]}


# ---------------------------------------------------------------- template and sample company
def _book(sheets: list[tuple[str, list[str], list[list], str | None]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    wb.remove(wb.active)
    for name, head, rows, note in sheets:
        ws = wb.create_sheet(name)
        if note:
            ws.append([note])
            ws["A1"].font = Font(italic=True, color="4C6360")
        ws.append(head)
        top = ws.max_row
        for c in ws[top]:
            c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="123C38"), Alignment(vertical="center")
        for r in rows:
            ws.append(r)
        ws.freeze_panes = f"A{top + 1}"
        for j, h in enumerate(head, 1):
            ws.column_dimensions[get_column_letter(j)].width = max(14, len(h) + 4)
            if rows and isinstance(rows[0][j - 1], date):
                for row in range(top + 1, ws.max_row + 1):
                    ws.cell(row, j).number_format = "yyyy-mm-dd"
    f = io.BytesIO()
    wb.save(f)
    return f.getvalue()


def coming_monday() -> date:
    t = date.today()
    return t + timedelta(days=(7 - t.weekday()) % 7)


PEOPLE_SHEETS = {"Employees", "Skills", "Budgets", "Staff List", "Competencies", "Budget"}


def only(sheets: list[tuple], part: str | None) -> list[tuple]:
    """One of the two files: who works where, or the week's shifts and work."""
    return [s for s in sheets if part is None or s[0] == "Read me" or (s[0] in PEOPLE_SHEETS) == (part == "people")]


def template(part: str | None = None) -> bytes:
    m = coming_monday()
    return _book(only([
        ("Read me", ["Sheet", "What to fill in", "Needed?"], [
            ["Employees", "One row per person. A name column is optional.", "Yes"], ["Shifts", "One row per person per day: last week or next week. The last four weeks help too.", "Yes"],
            ["Daily work", f"Hours of work each team had, per day, for at least {MIN_DAYS} days up to yesterday.", "Yes"], ["Skills", "Who can do what. Without it, nobody can be moved between teams.", "Recommended"],
            ["Time away", "Leave that falls in the planning week.", "Optional"], ["Open tasks", "Work waiting for someone.", "Optional"], ["Budgets", "Weekly staff budget per department.", "Optional"],
            ["Your own headings are fine", "The app recognises names such as 'Staff No.' or 'رقم الموظف'.", ""]], None),
        ("Employees", ["Employee ID", "Name", "Department", "Team", "Job role", "Hourly pay", "Open to extra shifts"], [["1001", "Example Person", "Operations", "Reception", "Receptionist", 40, "Yes"]], None),
        ("Skills", ["Employee ID", "Skill", "Level (1 to 5)", "Certified"], [["1001", "Guest service", 4, "No"]], None),
        ("Shifts", ["Employee ID", "Date", "Shift"], [["1001", m, "Morning"]], None),
        ("Daily work", ["Team", "Date", "Hours of work needed", "Backlog hours", "Overtime hours"], [["Reception", m - timedelta(days=1), 42.5, 0, 0]], None),
        ("Time away", ["Employee ID", "First day away", "Last day away"], [["1001", m + timedelta(days=2), m + timedelta(days=3)]], None),
        ("Open tasks", ["Team", "Task", "Estimated hours", "Due date", "Priority", "Skill needed", "Certificate needed", "Owner (employee ID)"], [["Reception", "Group arrival plan", 3, m + timedelta(days=4), "High", "Guest service", "No", None]], None),
        ("Budgets", ["Department", "Weekly budget"], [["Operations", 60000]], None)], part))


def sample(monday: date | None = None, part: str | None = None) -> bytes:
    """An example file: an invented hotel whose headings are deliberately messy. Nothing is loaded from it unless a person uploads it."""
    rng, m = np.random.default_rng(11), coming_monday() if monday is None else monday
    crews = [("Front Desk", "Guest Services", 11, .97, 1.42, "Front Desk Agent", 38, "Guest relations", "Booking system"), ("Concierge", "Guest Services", 7, .84, 1.0, "Concierge", 40, "Guest relations", "Local knowledge"),
             ("Housekeeping", "Rooms", 14, .86, 1.0, "Room Attendant", 30, "Room preparation", "Linen handling"), ("Laundry", "Rooms", 8, .84, .62, "Laundry Attendant", 28, "Linen handling", "Machine operation"),
             ("Restaurant", "Food and Beverage", 12, .85, .66, "Waiter", 32, "Table service", "Guest relations"), ("Kitchen", "Food and Beverage", 10, .87, 1.0, "Cook", 42, "Food safety", "Food preparation")]
    staff, comp, duty, load, leave, jobs, n = [], [], [], [], [], [], 0
    write = {"Front Desk": ["Front Desk", "front-desk", "Frontdesk"], "Housekeeping": ["Housekeeping", "Housekeping"]}
    first = ("Adam Aisha Omar Lina Sara Karim Maya Noor Leo Hana Ivan Rosa Tariq Vera Zain Uma").split()
    for name, dep, size, util, surge, role, rate, s1, s2 in crews:
        for k in range(size):
            n += 1
            sid, off = f"MV-{1000 + n}", {(2 * k) % 7, (2 * k + 1) % 7}
            staff.append([sid, f"{first[n % 16]} Example{n}", dep, name, role if k % 4 else f"Senior {role}", round(rate * (1.2 if k % 4 == 0 else 1), 1), "Y" if rng.random() < .55 else "N", f"0500000{n:03d}"])
            comp += [[sid, s1, ["Intermediate", "Advanced", "Expert"][int(rng.integers(0, 3))], "Yes" if s1 == "Food safety" else "No"], [sid, s2, "Intermediate", "No"]]
            if name in ("Restaurant", "Laundry", "Concierge") and rng.random() < .75:
                comp.append([sid, "Booking system", "Junior", "No"])
                if name == "Laundry":
                    comp.append([sid, "Guest relations", "Junior", "No"])
            if name == "Front Desk" and k in (0, 5) or name == "Concierge" and k == 1:
                comp.append([sid, "Complaint handling", "Advanced", "Yes"])
            for i in range(-28, 7):
                d = m + timedelta(days=i)
                if d.weekday() not in off and not (name == "Front Desk" and k == 2 and i >= 0):
                    duty.append([sid, d.strftime("%d/%m/%Y"), "AM" if k % 5 < 3 else "PM"])
        back = 0.0
        for i in range(-70, 0):
            f = 1 + (surge - 1) * min(1, (i + 11) / 4) if i >= -10 else 1.0
            dem = size * 5 / 7 * 6.5 * util * f * [1.02, 1, .98, 1, 1.03, 1.02, .95][(m + timedelta(days=i)).weekday()] * rng.normal(1, .04)
            over = max(0, dem - size * 5 / 7 * 6.5)
            ot = min(over, size * 1.1)
            back = max(0, back * .6 + over - ot)
            spell = write.get(name, [name])
            load.append([spell[i % len(spell)], (m + timedelta(days=i)).strftime("%d/%m/%Y"), round(dem, 1), round(back, 1), round(ot, 1)])
    leave.append(["MV-1003", m.strftime("%d/%m/%Y"), (m + timedelta(days=6)).strftime("%d/%m/%Y")])
    for i in range(24):
        hard = i % 3 == 0
        jobs.append(["Front Desk", f"{'Guest complaint' if hard else 'Group arrival'} {i + 1:02d}", 3 if hard else 2, (m + timedelta(days=int(rng.integers(1, 7)))).strftime("%d/%m/%Y"), "P1" if hard else "Normal", "Complaint handling" if hard else "Booking system", "Y" if hard else "N"])
    return _book(only([("Staff List", ["Staff No.", "Full Name", "Division", "Crew", "Designation", "Rate/Hr", "OK for OT?", "Mobile"], staff, "Marina View Hotel (fictional company, invented people)"),
                  ("Competencies", ["رقم الموظف", "Competency", "Proficiency", "Cert?"], comp, None), ("Duty Roster", ["Emp #", "Duty Date", "Shft"], duty, None), ("Daily Load", ["Crew Name", "Day", "Work Hrs Reqd", "Pending hrs", "OT hrs"], load, None),
                  ("Leave", ["Staff ID", "From", "Until"], leave, None), ("Tickets", ["Unit", "Subject", "Effort", "Deadline", "Urgency", "Required Skill", "Certified only"], jobs, None),
                  ("Budget", ["Division", "Budget per week"], [["Guest Services", 32000], ["Rooms", 30000], ["Food and Beverage", 36000]], None)], part))
