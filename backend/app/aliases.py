"""Recognises what a company calls things.

A heading is matched in five steps, from certain to uncertain:
  1. known     the heading is in the built-in list (English and Arabic)
  2. remembered a person corrected this heading before
  3. similar   the words are close enough (typos, abbreviations, word order)
  4. ai        a language model picks from the allowed fields (headings only, never the data)
  5. none      left for the person to choose
The values in the column must also make sense: a "date" column has to contain dates.
"""
from __future__ import annotations
import re
import unicodedata
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from functools import lru_cache

F = lambda label, need, typ, *names: {"label": label, "required": need, "type": typ, "aliases": names}
EMP_ID = F("Employee ID", True, "id", "employee id", "employee number", "employee code", "staff id", "staff number", "staff code", "worker id", "worker number", "personnel number", "payroll number",
           "badge number", "badge id", "badge", "file number", "associate id", "team member id", "colleague id", "crew id", "user id", "person id", "id", "employee", "staff",
           "رقم الموظف", "الرقم الوظيفي", "كود الموظف", "رقم العامل")
TEAM = F("Team", True, "text", "team", "team name", "section", "unit", "crew", "crew name", "group", "work group", "squad", "cost centre", "sub department", "work area", "outlet", "ward", "desk", "الفريق", "القسم الفرعي", "الوحدة", "المجموعة")
DATE = lambda *n: F("Date", True, "date", "date", "day", "work date", "working date", "calendar date", *n, "التاريخ", "اليوم")

KINDS = {
    "employees": {"label": "Employees", "required": True, "names": ("employees", "staff", "staff list", "workforce", "people", "personnel", "headcount", "team members", "employee master", "الموظفين", "الموظفون"), "fields": {
        "employee_id": EMP_ID, "team": TEAM,
        "department": F("Department", False, "text", "department", "department name", "division", "business unit", "function", "directorate", "branch", "area", "القسم", "الإدارة", "الادارة"),
        "role": F("Job role", False, "text", "job role", "role", "job title", "title", "position", "designation", "occupation", "job", "grade title", "المسمى الوظيفي", "الوظيفة", "المنصب"),
        "hourly_rate": F("Hourly pay", False, "number", "hourly rate", "hourly pay", "rate per hour", "pay rate", "rate", "wage", "hourly wage", "cost per hour", "hourly cost", "أجر الساعة", "الأجر بالساعة"),
        "open_to_extra": F("Open to extra shifts", False, "bool", "open to extra shifts", "open to extra", "extra shifts", "available for overtime", "overtime ok", "ok for overtime", "accepts overtime", "willing to work overtime", "volunteer overtime", "متاح للعمل الإضافي")}},
    "skills": {"label": "Skills", "required": False, "names": ("skills", "competencies", "skill matrix", "capabilities", "qualifications", "certifications", "training", "المهارات"), "fields": {
        "employee_id": EMP_ID,
        "skill": F("Skill", True, "text", "skill", "skill name", "competency", "competence", "capability", "qualification", "certificate", "certification name", "training", "course", "المهارة", "الكفاءة"),
        "level": F("Level (1 to 5)", False, "level", "level", "skill level", "proficiency", "proficiency level", "rating", "score", "expertise", "المستوى", "مستوى المهارة"),
        "certified": F("Certified", False, "bool", "certified", "is certified", "certification", "licensed", "accredited", "has certificate", "معتمد", "حاصل على شهادة")}},
    "roster": {"label": "Shifts", "required": True, "names": ("shifts", "roster", "duty roster", "rota", "schedule", "timetable", "shift plan", "assignments", "جدول المناوبات", "المناوبات"), "fields": {
        "employee_id": EMP_ID, "date": DATE("shift date", "duty date", "roster date", "scheduled date"),
        "shift": F("Shift", False, "shift", "shift", "shift type", "shift name", "duty", "duty type", "shift code", "slot", "start time", "shift start", "from time", "المناوبة", "نوع المناوبة", "الوردية")}},
    "workload": {"label": "Daily work", "required": True, "names": ("workload", "daily work", "demand", "daily load", "volume", "work volume", "activity", "حجم العمل"), "fields": {
        "team": TEAM, "date": DATE("activity date", "report date"),
        "demand_hours": F("Hours of work needed", True, "number", "hours of work needed", "work hours needed", "work hours required", "required hours", "demand hours", "demand", "workload", "workload hours", "work hours", "hours needed", "hours required", "labour hours required", "ساعات العمل المطلوبة", "ساعات العمل"),
        "backlog_hours": F("Backlog hours", False, "number", "backlog hours", "backlog", "pending hours", "outstanding hours", "unfinished hours", "open hours", "carry over hours", "الأعمال المتأخرة"),
        "overtime_hours": F("Overtime hours", False, "number", "overtime hours", "overtime", "extra hours", "additional hours", "ساعات العمل الإضافية", "العمل الإضافي")}},
    "absences": {"label": "Time away", "required": False, "names": ("absences", "leave", "leaves", "time off", "vacation", "holidays", "annual leave", "الإجازات"), "fields": {
        "employee_id": EMP_ID,
        "start": F("First day away", True, "date", "first day away", "start date", "start", "from", "from date", "leave start", "date from", "absent from", "begin", "من تاريخ", "تاريخ البداية"),
        "end": F("Last day away", False, "date", "last day away", "end date", "end", "to", "until", "to date", "leave end", "date to", "return date", "till", "إلى تاريخ", "تاريخ النهاية")}},
    "tasks": {"label": "Open tasks", "required": False, "names": ("tasks", "open tasks", "tickets", "jobs", "work orders", "cases", "requests", "المهام"), "fields": {
        "team": TEAM,
        "title": F("Task", True, "text", "task", "task name", "title", "subject", "description", "summary", "ticket", "work order", "job name", "المهمة", "الوصف"),
        "est_hours": F("Estimated hours", False, "number", "estimated hours", "hours", "effort", "effort hours", "duration", "estimate", "planned hours", "الساعات المقدرة"),
        "due": F("Due date", False, "date", "due date", "due", "deadline", "target date", "complete by", "تاريخ الاستحقاق"),
        "priority": F("Priority", False, "text", "priority", "urgency", "importance", "severity", "الأولوية"),
        "skill": F("Skill needed", False, "text", "skill needed", "required skill", "skill required", "skill", "needs skill", "المهارة المطلوبة"),
        "certified": F("Certificate needed", False, "bool", "certificate needed", "certification required", "certified only", "needs certificate", "يتطلب شهادة"),
        "employee_id": {**EMP_ID, "label": "Owner (employee ID)", "required": False, "aliases": ("owner", "assignee", "assigned to", "responsible", "owner id", "assignee id", "handled by", "employee id", "staff number", "المسؤول")}}},
    "budgets": {"label": "Budgets", "required": False, "names": ("budgets", "budget", "department budgets", "الميزانية"), "fields": {
        "department": F("Department", True, "text", "department", "department name", "division", "business unit", "القسم", "الإدارة"),
        "weekly_budget": F("Weekly budget", True, "number", "weekly budget", "budget", "budget per week", "staff budget", "labour budget", "الميزانية الأسبوعية", "الميزانية")}}}
# A day's attendance list. It is uploaded on its own page, so it is not one of the company's files above.
ATTENDANCE = {"label": "Attendance", "required": False, "names": ("attendance", "attendance sheet", "daily attendance", "time sheet", "timesheet", "الحضور"), "fields": {
    "employee_id": {**EMP_ID, "required": False}, "team": {**TEAM, "required": False}, "date": {**DATE("attendance date", "shift date"), "required": False},
    "status": F("Status", False, "text", "status", "attendance", "attendance status", "present or absent", "presence", "remarks", "الحالة", "الحضور"),
    "time_in": F("Time in", False, "any", "time in", "in", "check in", "clock in", "punch in", "arrival", "in time", "وقت الحضور", "وقت الدخول"),
    "time_out": F("Time out", False, "any", "time out", "out", "check out", "clock out", "punch out", "departure", "out time", "وقت الانصراف", "وقت الخروج"),
    "role": KINDS["employees"]["fields"]["role"]}}
# Personal details the planner does not need. They are recognised so they can be left out.
PERSONAL = ("name", "full name", "employee name", "staff name", "first name", "last name", "surname", "family name", "middle name", "email", "email address", "phone", "phone number", "mobile", "mobile number", "telephone", "address",
            "home address", "date of birth", "birth date", "dob", "age", "gender", "sex", "nationality", "passport", "passport number", "emirates id", "national id", "visa number", "visa", "iban", "bank account", "religion", "marital status",
            "emergency contact", "leave reason", "reason", "medical reason", "diagnosis", "salary", "monthly salary", "الاسم", "اسم الموظف", "الهاتف", "البريد الإلكتروني", "الجنسية", "رقم الجواز", "رقم الهوية", "تاريخ الميلاد", "الراتب")
SHORT = {"emp": "employee", "empl": "employee", "dept": "department", "dep": "department", "no": "number", "num": "number", "nr": "number", "nbr": "number", "hrs": "hours", "hr": "hour", "ot": "overtime", "qty": "quantity", "reqd": "required", "req": "required",
         "dt": "date", "desc": "description", "est": "estimated", "avail": "available", "cert": "certified", "certs": "certified", "prio": "priority", "pos": "position", "desig": "designation", "shft": "shift", "mgr": "manager", "center": "centre", "centers": "centre", "labor": "labour",
         "tel": "telephone", "org": "organisation", "wk": "week", "wkly": "weekly", "accreditation": "certified"}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def norm(text) -> str:
    return _norm(str(text or ""))


@lru_cache(maxsize=20_000)
def _norm(text: str) -> str:
    """'EmpNo.' -> 'employee number', 'Work_Date' -> 'work date'."""
    s = unicodedata.normalize("NFKC", text).translate(ARABIC_DIGITS)
    s = re.sub(r"[\u064b-\u065f\u0640]", "", s)                                  # Arabic vowel marks and stretching
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s).replace("#", " number ").replace("&", " and ")
    words = re.sub(r"[^\w]+|_", " ", s.lower()).split()
    return " ".join(SHORT.get(w, w) for w in words)


@lru_cache(maxsize=50_000)
def similarity(a: str, b: str) -> float:
    """0 to 1. Word by word, so order does not matter and one typo costs little."""
    if a == b:
        return 1.0
    x, y = a.split(), b.split()
    if not x or not y:
        return 0.0
    best = lambda w, ws: max((SequenceMatcher(None, w, v).ratio() if min(len(w), len(v)) > 2 else float(w == v)) for v in ws)
    good = lambda r: r if r >= .75 else 0.0
    words = (sum(good(best(w, y)) for w in x) + sum(good(best(w, x)) for w in y)) / (len(x) + len(y))
    whole = SequenceMatcher(None, a.replace(" ", ""), b.replace(" ", "")).ratio()
    return max(words, whole if whole >= .85 else 0.0)


# ---------------------------------------------------------------- values
YES = {"yes", "y", "true", "1", "x", "✓", "ok", "certified", "نعم", "valid", "available"}
NO = {"no", "n", "false", "0", "", "-", "none", "لا", "expired", "not certified", "n/a"}
SHIFTS = {"Morning": ("morning", "am", "early", "day", "first", "m", "a shift", "shift 1", "1", "صباحي", "صباحية", "الصباح"), "Afternoon": ("afternoon", "pm", "evening", "late", "second", "e", "swing", "b shift", "shift 2", "2", "مسائي", "مسائية", "المساء"),
          "Night": ("night", "overnight", "graveyard", "third", "n", "c shift", "shift 3", "3", "ليلي", "ليلية", "الليل")}
LEVELS = {"none": 0, "beginner": 1, "basic": 2, "novice": 1, "trainee": 1, "junior": 2, "intermediate": 3, "competent": 3, "good": 3, "advanced": 4, "senior": 4, "very good": 4, "expert": 5, "master": 5, "excellent": 5, "مبتدئ": 1, "متوسط": 3, "متقدم": 4, "خبير": 5}
PRIORITY = {"Low": ("low", "minor", "p4", "4", "منخفضة"), "Medium": ("medium", "normal", "standard", "moderate", "p3", "3", "متوسطة"), "High": ("high", "major", "important", "p2", "2", "عالية"), "Urgent": ("urgent", "critical", "emergency", "asap", "p1", "1", "عاجلة")}


def blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def to_id(v) -> str | None:
    if blank(v):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = re.sub(r"\s+", "", str(v).translate(ARABIC_DIGITS)).upper()
    return s.lstrip("0") or s if s.isdigit() else s


def to_number(v) -> float | None:
    if isinstance(v, bool) or blank(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"(?i)aed|usd|dhs?|hours?|hrs?|h$|[\s,$€£]", "", str(v).translate(ARABIC_DIGITS).replace("٫", ".").replace("٬", ""))
    try:
        return float(s)
    except ValueError:
        return None


def to_bool(v) -> bool | None:
    if isinstance(v, bool):
        return v
    s = "" if v is None else str(v).strip().lower()
    s = s[:-2] if s.endswith(".0") else s
    return True if s in YES else False if s in NO else None


def pick(v, table) -> str | None:
    n = norm(v)
    for out, names in table.items():
        if n in names or n == out.lower() or n.removesuffix(" shift") in names or n.removesuffix(" shift") == out.lower():
            return out
    return None


def to_shift(v) -> str | None:
    if blank(v):
        return None
    if isinstance(v, timedelta):
        h = v.seconds // 3600
    elif hasattr(v, "hour"):
        h = v.hour
    else:
        if s := pick(v, SHIFTS):
            return s
        m = re.match(r"\s*(\d{1,2})[:.h](\d{2})\s*(am|pm)?", str(v).translate(ARABIC_DIGITS), re.I)
        if not m:
            return None
        h = int(m.group(1)) % 12 + 12 * (m.group(3).lower() == "pm") if m.group(3) else int(m.group(1))
    return "Morning" if 4 <= h < 12 else "Afternoon" if 12 <= h < 20 else "Night"


def to_level(v) -> int | None:
    if isinstance(v, str) and norm(v) in LEVELS:
        return LEVELS[norm(v)]
    n = to_number(str(v).split("/")[0]) if v is not None else None
    return int(max(1, min(5, round(n / 20 if n > 10 else n / 2 if n > 5 else n)))) if n is not None else None


FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%b %d %Y", "%B %d %Y")


def date_parser(values):
    """Works out once per column whether 03/04/2027 means 3 April (usual in the UAE) or 4 March."""
    parts = [m for v in values if isinstance(v, str) and (m := re.match(r"\s*(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", v.translate(ARABIC_DIGITS)))]
    month_first = any(int(m.group(2)) > 12 for m in parts) and not any(int(m.group(1)) > 12 for m in parts)

    def parse(v) -> date | None:
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, date):
            return v
        if not isinstance(v, str) or not v.strip():
            return None
        s = v.translate(ARABIC_DIGITS).replace(",", " ").strip()
        s = re.sub(r"^(mon|tue|wed|thu|fri|sat|sun)\w*\s+", "", s, flags=re.I)
        if m := re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", s):
            a, b, y = (int(x) for x in m.groups())
            d, mo = (b, a) if month_first else (a, b)
            try:
                return date(y + 2000 if y < 100 else y, mo, d)
            except ValueError:
                return None
        s = re.split(r"[T]|\s+\d{1,2}:", s)[0].strip()
        for f in FORMATS:
            try:
                return datetime.strptime(re.sub(r"\s+", " ", s), f).date()
            except ValueError:
                pass
        return None
    return parse


def fits(typ: str, values: list) -> float | None:
    """Share of the filled cells that make sense for this type; None when there is nothing to judge."""
    v = [x for x in values if not blank(x)][:60]
    if not v:
        return None
    dp = date_parser(v)
    test = {"date": lambda x: dp(x) is not None, "number": lambda x: to_number(x) is not None, "bool": lambda x: to_bool(x) is not None, "shift": lambda x: to_shift(x) is not None,
            "level": lambda x: to_level(x) is not None, "id": lambda x: not isinstance(x, (datetime, date)) and to_id(x) is not None and len(str(x)) <= 40, "any": lambda x: True, "text": lambda x: not isinstance(x, (datetime, date)) and to_number(x) is None}[typ]
    return sum(map(bool, map(test, v))) / len(v)


# ---------------------------------------------------------------- headings
def score(header: str, field: dict, values: list, fit=fits) -> tuple[float, str]:
    """Best match for the heading as written, or without a remark in brackets: 'Rate (AED)' is 'Rate'."""
    short = re.sub(r"[(\[].*?[)\]]", " ", str(header)).strip()
    full = _score(header, field, values, fit)
    return max(full, _score(short, field, values, fit), key=lambda x: x[0]) if short and short != str(header).strip() else full


def _score(header: str, field: dict, values: list, fit) -> tuple[float, str]:
    n = norm(header)
    names = [norm(a) for a in field["aliases"]]
    s, how = (1.0, "known") if n in names else (max((similarity(n, a) for a in names), default=0) * .95, "similar")
    if s < .72:
        return s, how
    ok = fit(field["type"], values)
    if ok is not None and ok < .6:
        s -= .45                                    # the words match, the contents do not
    return s, how


@lru_cache(maxsize=5_000)
def is_personal(header: str) -> bool:
    n = norm(header)
    return any(similarity(n, norm(p)) >= .93 for p in PERSONAL)


def match_columns(kind: str, headers: list[str], columns: list[list], remembered: dict[str, str]) -> list[dict]:
    """One field per column and one column per field; the surest pair wins first."""
    fields, pairs = (ATTENDANCE if kind == "attendance" else KINDS[kind])["fields"], []
    out = [{"header": h, "field": None, "how": "none", "confidence": 0.0} for h in headers]
    for i, h in enumerate(headers):
        n = norm(h)
        for f, spec in fields.items():
            s, how = score(h, spec, columns[i])
            if how != "known" and remembered.get(n) == f:
                s, how = .99, "remembered"
            if how == "similar" and is_personal(h):
                continue
            if s >= .72:
                pairs.append((s, -i, f, how))
    used = set()
    for s, i, f, how in sorted(pairs, reverse=True):
        if out[-i]["field"] is None and f not in used:
            out[-i].update(field=f, how=how, confidence=round(min(1, s), 2))
            used.add(f)
    for o in out:
        if o["field"] is None and is_personal(o["header"]):
            o["how"] = "personal"
    return out


def sheet_kind(name: str, headers: list[str], columns: list[list], remembered: dict) -> tuple[str | None, float]:
    """The sheet's own name helps, but the columns decide."""
    best = (None, 0.0)
    for kind, spec in KINDS.items():
        m = match_columns(kind, headers, columns, remembered.get(kind, {}))
        got = {c["field"]: c["confidence"] for c in m if c["field"]}
        req = [f for f, s in spec["fields"].items() if s["required"]]
        named = max(similarity(norm(name), norm(a)) for a in spec["names"])
        need = sum(got.get(f, 0) for f in req) / len(req)
        extra = sum(v for f, v in got.items() if f not in req) / max(1, len(spec["fields"]) - len(req))
        total = .55 * need + .15 * extra + .3 * (named if named >= .75 else 0)
        if total > best[1] and (need >= .5 or named >= .9):
            best = (kind, total)
    return best if best[1] >= .45 else (None, best[1])


# ---------------------------------------------------------------- names of teams, departments and skills
class Names:
    """Treats 'Front Desk', 'front-desk' and 'Frnt Desk' as one name, but keeps 'Team 1' and 'Team 2' apart."""

    def __init__(self):
        self.known: dict[str, str] = {}
        self.merged: dict[str, dict] = {}

    @staticmethod
    def _same(a: str, b: str) -> float:
        x, y = a.split(), b.split()
        if re.findall(r"\d+", a) != re.findall(r"\d+", b) or {w for w in x if len(w) == 1} != {w for w in y if len(w) == 1}:
            return 0.0
        if a.replace(" ", "") == b.replace(" ", ""):
            return .99
        for p, q in ((x, b), (y, a)):
            if len(p) > 1 and len(q) > 1 and "".join(w[0] for w in p) == q:
                return .9
        r = SequenceMatcher(None, a, b).ratio()
        same_shape = len(x) == len(y) and all(SequenceMatcher(None, p, q).ratio() >= .75 for p, q in zip(x, y))
        return r if r >= .85 and same_shape else 0.0

    def find(self, raw, add: bool) -> str | None:
        if blank(raw):
            return None
        text = re.sub(r"\s+", " ", str(raw).strip())[:80]
        n = norm(text)
        if n in self.known:
            if text not in (self.known[n], *self.merged) and text.casefold() != self.known[n].casefold():
                self.merged[text] = {"from": text, "to": self.known[n]}
            return self.known[n]
        best = max(((self._same(n, k), k) for k in self.known), default=(0, None))
        if best[0]:
            self.known[n] = self.known[best[1]]
            self.merged[text] = {"from": text, "to": self.known[n]}
            return self.known[n]
        if add:
            self.known[n] = text
            return text
        return None
