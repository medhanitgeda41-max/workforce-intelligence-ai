"""Recognises what a company calls things.

A heading is matched in four steps, from certain to uncertain:
  1. known     the heading is in the built-in list (English and Arabic)
  2. similar   the words are close enough (typos, abbreviations, word order)
  3. ai        a language model picks from the allowed fields (headings only, never the data)
  4. none      left for the person to choose
The values in the column must also make sense: a "date" column has to contain dates.
"""
from __future__ import annotations
import re
import unicodedata
from datetime import date, datetime
from difflib import SequenceMatcher
from functools import lru_cache

F = lambda label, need, typ, *names: {"label": label, "required": need, "type": typ, "aliases": names}
NUMBER = F("Employee ID", False, "id", "employee id", "employee number", "employee code", "staff id", "staff number", "staff code", "worker id", "worker number", "personnel number", "payroll number",
           "badge number", "badge id", "badge", "file number", "associate id", "team member id", "colleague id", "crew id", "user id", "person id", "id", "رقم الموظف", "الرقم الوظيفي", "كود الموظف", "رقم العامل")
NAME = F("Name", False, "text", "name", "full name", "employee name", "staff name", "worker name", "employee", "staff", "person", "colleague", "worker", "member", "team member", "crew member", "associate", "name of employee", "اسم", "الاسم", "اسم الموظف", "اسم العامل")
DEPARTMENT = F("Department", True, "text", "department", "department name", "division", "business unit", "function", "directorate", "branch", "area", "section", "unit", "outlet", "ward", "cost centre", "القسم", "الإدارة", "الادارة", "الوحدة")
TEAM = F("Team", False, "text", "team", "team name", "crew", "crew name", "group", "work group", "squad", "sub department", "desk", "الفريق", "القسم الفرعي", "المجموعة")
ROLE = F("Job role", False, "text", "job role", "role", "job title", "title", "position", "designation", "occupation", "job", "المسمى الوظيفي", "الوظيفة", "المنصب")
DATE = F("Date", True, "date", "date", "day", "work date", "working date", "calendar date", "activity date", "report date", "attendance date", "shift date", "التاريخ", "اليوم")

KINDS = {
    "employees": {"label": "Employees", "names": ("employees", "staff", "staff list", "workforce", "people", "personnel", "headcount", "team members", "الموظفين", "الموظفون"), "fields": {
        "name": {**NAME, "required": True}, "first_name": F("First name", False, "text", "first name", "given name", "forename", "الاسم الأول"), "last_name": F("Last name", False, "text", "last name", "surname", "family name", "اسم العائلة"), "number": NUMBER, "department": DEPARTMENT, "team": TEAM, "role": ROLE,
        "skills": F("Skills", False, "any", "skills", "skill", "competencies", "qualifications", "certifications", "capabilities", "expertise", "trained in", "skillset", "skill set", "competency", "المهارات", "المهارة"),
        "available_hours": F("Weekly hours", False, "number", "weekly hours", "hours per week", "available hours", "contract hours", "contracted hours", "working hours", "hours", "weekly contract hours", "contract hours per week", "ساعات العمل الأسبوعية"),
        "hourly_cost": F("Hourly pay", False, "number", "hourly pay", "hourly cost", "hourly rate", "rate per hour", "pay rate", "rate", "wage", "hourly wage", "cost per hour", "أجر الساعة", "الأجر بالساعة"),
        "monthly_pay": F("Monthly pay", False, "number", "monthly pay", "monthly salary", "salary", "basic salary", "gross salary", "pay per month", "الراتب", "الراتب الشهري"),
        "also": F("Can also work in", False, "any", "can also work in", "also works in", "other departments", "second department", "cross trained", "cross trained in", "backup department", "can help in")}},
    "work": {"label": "Daily work", "names": ("daily work", "work", "work history", "workload", "demand", "volume", "activity", "حجم العمل"), "fields": {
        "department": DEPARTMENT, "date": DATE,
        "hours": F("Hours of work", True, "number", "hours of work", "hours of work needed", "work hours needed", "work hours", "hours worked", "hours", "required hours", "demand hours", "demand", "workload", "workload hours", "hours needed", "hours required", "labour hours", "total hours", "man hours", "manhours", "staff hours", "total work hours", "total labour hours", "service hours", "ساعات العمل المطلوبة", "ساعات العمل")}},
    "tasks": {"label": "Open tasks", "names": ("tasks", "open tasks", "tickets", "jobs", "work orders", "cases", "requests", "projects", "المهام"), "fields": {
        "title": F("Task", True, "text", "task", "task name", "title", "subject", "description", "summary", "ticket", "work order", "job name", "job", "activity", "project", "المهمة", "الوصف"), "department": DEPARTMENT,
        "hours_required": F("Hours required", True, "number", "hours required", "estimated hours", "hours", "effort", "effort hours", "duration", "estimate", "planned hours", "hours needed", "الساعات المقدرة"),
        "hours_completed": F("Hours done", False, "number", "hours done", "hours completed", "completed hours", "hours spent", "progress hours", "actual hours"),
        "required_skill": F("Skill needed", False, "text", "skill needed", "required skill", "skill required", "skill", "needs skill", "expertise", "expertise needed", "trade", "المهارة المطلوبة"),
        "priority": F("Priority", False, "text", "priority", "urgency", "importance", "severity", "الأولوية")}}}
# A day's attendance list is uploaded in its own box, so it is not one of the files above.
ATTENDANCE = {"label": "Attendance", "names": ("attendance",), "fields": {
    "name": NAME, "number": NUMBER, "department": {**DEPARTMENT, "required": False}, "date": {**DATE, "required": False},
    "status": F("Status", False, "text", "status", "attendance", "attendance status", "present or absent", "presence", "remarks", "الحالة", "الحضور"),
    "time_in": F("Time in", False, "any", "time in", "in", "check in", "clock in", "punch in", "arrival", "in time", "وقت الحضور", "وقت الدخول")}}
# Personal details the planner does not need. They are recognised so they can be left out.
PERSONAL = ("email", "email address", "phone", "phone number", "mobile", "mobile number", "telephone", "address",
            "home address", "date of birth", "birth date", "dob", "age", "gender", "sex", "nationality", "passport", "passport number", "emirates id", "national id", "visa number", "visa", "iban", "bank account", "religion", "marital status",
            "emergency contact", "leave reason", "reason", "medical reason", "diagnosis", "الهاتف", "البريد الإلكتروني", "الجنسية", "رقم الجواز", "رقم الهوية", "تاريخ الميلاد")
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
    test = {"date": lambda x: dp(x) is not None, "number": lambda x: to_number(x) is not None, "bool": lambda x: to_bool(x) is not None, 
            "id": lambda x: not isinstance(x, (datetime, date)) and to_id(x) is not None and len(str(x)) <= 40, "any": lambda x: True, "text": lambda x: not isinstance(x, (datetime, date)) and to_number(x) is None}[typ]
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


def match_columns(kind: str, headers: list[str], columns: list[list]) -> list[dict]:
    """One field per column and one column per field; the surest pair wins first."""
    fields, pairs = (ATTENDANCE if kind == "attendance" else KINDS[kind])["fields"], []
    out = [{"header": h, "field": None, "how": "none", "confidence": 0.0} for h in headers]
    for i, h in enumerate(headers):
        for f, spec in fields.items():
            s, how = score(h, spec, columns[i])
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


def sheet_kind(name: str, headers: list[str], columns: list[list]) -> tuple[str | None, float]:
    """The sheet's own name helps, but the columns decide."""
    best = (None, 0.0)
    for kind, spec in KINDS.items():
        m = match_columns(kind, headers, columns)
        got = {c["field"]: c["confidence"] for c in m if c["field"]}
        if "first_name" in got:
            got.setdefault("name", got["first_name"])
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
