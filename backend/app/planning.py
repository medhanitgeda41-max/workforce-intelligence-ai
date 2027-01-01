"""All the numbers: the forecast, the capacity picture and the lowest-cost shift plans.

Nothing here comes from a language model. Every figure is worked out from the uploaded data.
"""
import json
import math
from collections import defaultdict
from datetime import date, timedelta

import numpy as np
from sqlalchemy import select

from . import aliases as A
from .db import Assignment, Attendance, Employee, Organisation, Plan, Task, WorkDay
from .forecast import forecast

MIN_DAYS, KEEP_DAYS, DAYS_A_WEEK = 35, 182, 6
r1 = lambda x: round(float(x), 1)


def series(db, org_id: int) -> tuple[date | None, dict]:
    """-> last day with data, {department: (hours per day, first day, filled-in days)}."""
    rows = defaultdict(dict)
    for w in db.scalars(select(WorkDay).where(WorkDay.org_id == org_id)):
        rows[w.department][w.day] = w.hours
    if not rows:
        return None, {}
    last, out = max(max(d) for d in rows.values()), {}
    for dep, got in rows.items():
        first = max(min(got), last - timedelta(days=KEEP_DAYS - 1))
        days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        open_share = [np.mean([d in got for d in days if d.weekday() == wd] or [0]) for wd in range(7)]
        y, filled = [], 0
        for i, d in enumerate(days):
            if d in got:
                y.append(got[d])
            elif open_share[d.weekday()] < .5 or i < 7:
                y.append(0.0)                           # this department is normally closed on that weekday
            else:
                y.append(y[i - 7])
                filled += 1
        out[dep] = (y, first, filled)
    return last, out


def past_plans(db, org_id: int) -> list[dict]:
    """How right were earlier forecasts? Compares them with work uploaded afterwards."""
    actual = {(w.department, w.day): w.hours for w in db.scalars(select(WorkDay).where(WorkDay.org_id == org_id))}
    out, weeks = [], set()
    for p in db.scalars(select(Plan).where(Plan.org_id == org_id).order_by(Plan.id.desc()).limit(30)):
        if p.week_start in weeks:
            continue
        weeks.add(p.week_start)
        pairs = defaultdict(list)
        for dep, fc in json.loads(p.payload)["forecast"].items():
            for i, v in enumerate(fc):
                if (a := actual.get((dep, p.week_start + timedelta(days=i)))) is not None:
                    pairs[dep].append((v, a))
        flat = [x for v in pairs.values() for x in v]
        if len({i for v in pairs.values() for i in range(len(v))}) >= 3 and sum(a for _, a in flat) > 0:
            out.append({"week": p.week_start.isoformat(), "error_pct": r1(100 * sum(abs(f - a) for f, a in flat) / sum(a for _, a in flat)), "forecast": r1(sum(f for f, _ in flat)), "actual": r1(sum(a for _, a in flat)),
                        "ratio": {d: float(np.clip(sum(a for _, a in v) / max(1e-9, sum(f for f, _ in v)), .9, 1.1)) for d, v in pairs.items() if len(v) >= 3}})
    return out


def outlook(db, org_id: int, learn=True) -> dict | None:
    """The forecast for the seven days after the newest uploaded day."""
    last, data = series(db, org_id)
    if not last:
        return None
    start = last + timedelta(days=1)
    days = [start + timedelta(days=i) for i in range(7)]
    checks = past_plans(db, org_id) if learn else []
    ratio = checks[0]["ratio"] if checks else {}
    deps, short = {}, {}
    for dep, (y, first, filled) in sorted(data.items()):
        if len(y) < MIN_DAYS:
            short[dep] = len(y)
            continue
        wd = [(first + timedelta(days=i)).weekday() for i in range(len(y))]
        f = forecast(y, wd, [d.weekday() for d in days], ratio.get(dep, 1.0))
        deps[dep] = {"days": [r1(x) for x in f["demand"]], "low": [r1(x) for x in f["low"]], "high": [r1(x) for x in f["high"]], "method": f["method"], "error_pct": r1(100 * f["wape"]),
                     "last_week": r1(sum(y[-7:])), "total": r1(sum(f["demand"])), "history": [r1(x) for x in y[-28:]], "history_start": (last - timedelta(days=27)).isoformat(), "filled": filled, "learned": round(ratio.get(dep, 1.0), 3)}
    weight = sum(d["total"] for d in deps.values())
    return {"week_start": start.isoformat(), "days": [d.isoformat() for d in days], "departments": deps, "too_short": short, "checks": [{k: v for k, v in c.items() if k != "ratio"} for c in checks],
            "error_pct": r1(sum(d["error_pct"] * d["total"] for d in deps.values()) / weight) if weight else None}


def presence(db, org_id: int) -> dict[str, float]:
    """Share of listed people who really came, per department, over the newest 28 days. Needs three days or more."""
    rows = db.execute(select(Employee.department, Attendance.day, Attendance.status).join(Employee, Employee.id == Attendance.employee_id).where(Attendance.org_id == org_id)).all()
    if not rows:
        return {}
    since, got = max(r.day for r in rows) - timedelta(days=27), defaultdict(list)
    for dep, day, status in rows:
        if day >= since:
            got[dep].append((day, status in ("present", "late")))
    return {d: max(.5, float(np.mean([ok for _, ok in v]))) for d, v in got.items() if len({day for day, _ in v}) >= 3}


def split(s: str) -> list[str]:
    return [x for p in (s or "").split(",") if (x := p.strip())]


def situation(db, org_id: int) -> dict:
    """Employees, open tasks, forecast and capacity in one JSON-ready picture."""
    org = db.get(Organisation, org_id)
    people = db.scalars(select(Employee).where(Employee.org_id == org_id, Employee.active).order_by(Employee.id)).all()
    tasks = db.scalars(select(Task).where(Task.org_id == org_id, Task.status == "open").order_by(Task.id)).all()
    out, came = outlook(db, org_id), presence(db, org_id)
    deps = sorted({e.department for e in people} | set(out["departments"] if out else ()) | {t.department for t in tasks})
    s = {"people": len(people), "departments": {}, "outlook": out, "max_week_hours": org.max_week_hours, "overtime_rate": org.overtime_rate}
    for d in deps:
        team, todo = [e for e in people if e.department == d], [t for t in tasks if t.department == d]
        fc = out["departments"].get(d) if out else None
        weekly, rest = sum(e.available_hours for e in team), sum(t.hours_required - t.hours_completed for t in todo)
        skills = defaultdict(lambda: {"people": 0, "capacity": 0.0, "needed": 0.0, "name": ""})
        for e in team:
            for k in split(e.skills):
                x = skills[A.norm(k)]
                x.update(name=x["name"] or k, people=x["people"] + 1, capacity=x["capacity"] + e.available_hours)
        for t in todo:
            if t.required_skill:
                x = skills[A.norm(t.required_skill)]
                x.update(name=x["name"] or t.required_skill, needed=x["needed"] + t.hours_required - t.hours_completed)
        row = {"people": len(team), "weekly_hours": r1(weekly), "presence": round(came[d], 3) if d in came else None, "task_hours": r1(rest), "tasks": len(todo),
               "skills": sorted(({**v, "capacity": r1(v["capacity"]), "needed": r1(v["needed"])} for v in skills.values()), key=lambda v: (-v["needed"], -v["people"]))[:12], "need": None, "have": None}
        if fc:
            opened = [x > .5 for x in fc["days"]]
            n = sum(opened) or 1
            row["need"] = [r1(x + (rest / n if o else 0)) for x, o in zip(fc["days"], opened)]
            row["have"] = [r1(weekly * came.get(d, 1) / n) if o else 0.0 for o in opened]
        s["departments"][d] = row
    return s


# ---------------------------------------------------------------- shift plans
OPTIONS = (("Minimal-change plan", False, False, "People stay in their own department and work only their normal hours."),
           ("Balanced plan", True, False, "People who can also work elsewhere may help another department. Nobody works extra shifts."),
           ("Cost-optimised plan", True, True, "People may help another department and work at most one extra shift, where that costs least."))


def build_plans(db, org_id: int) -> list[dict]:
    """Three ways to staff the week, each the cheapest within its own rules. Best first."""
    org, out = db.get(Organisation, org_id), outlook(db, org_id)
    if not out or not out["departments"]:
        return []
    people = db.scalars(select(Employee).where(Employee.org_id == org_id, Employee.active).order_by(Employee.id)).all()
    tasks = db.scalars(select(Task).where(Task.org_id == org_id, Task.status == "open")).all()
    came, deps = presence(db, org_id), list(out["departments"])
    known = [e.hourly_cost for e in people if e.hourly_cost]
    average = {d: float(np.mean([e.hourly_cost for e in people if e.department == d and e.hourly_cost] or known or [1])) for d in {e.department for e in people}}
    groups = defaultdict(list)                          # people who are the same for planning are planned together and share shifts fairly
    for e in people:
        weekly = min(e.available_hours, org.max_week_hours)
        if weekly < 1:
            continue
        n = min(DAYS_A_WEEK, max(1, math.ceil(weekly / 8 - 1e-9)))
        groups[e.department, n, round(weekly / n, 2), e.hourly_cost or round(average[e.department], 2), tuple(sorted(d for d in split(e.also) if d in deps)), tuple(sorted({A.norm(k) for k in split(e.skills)}))].append(e)
    jobs = defaultdict(list)
    for t in tasks:
        if t.department in deps and t.hours_required > t.hours_completed:
            jobs[t.department, A.norm(t.required_skill)].append(t)
    plans, seen = [], set()
    for title, move, extra, idea in OPTIONS:
        p = solve(org, out, groups, jobs, deps, came, move, extra)
        mark = (p["short_hours"], p["raw_cost"], p["overtime_hours"], p["helper_shifts"])
        # The extra freedom changed nothing, or the time ran out before it helped: keep the simpler plan only.
        if mark in seen or not p["proven"] and any(q["short_hours"] < p["short_hours"] - 1 for q in plans):
            continue
        seen.add(mark)
        p.update(title=title, idea=idea, cost=p["raw_cost"] if known else None, pay_known=len(known), people=len(people), week_start=out["week_start"], days=out["days"],
                 forecast={d: f["days"] for d, f in out["departments"].items()}, max_week_hours=org.max_week_hours, overtime_rate=org.overtime_rate)
        plans.append(p)
    plans.sort(key=lambda p: (round(p["short_hours"]), p["raw_cost"]))
    return plans


def solve(org, out, groups, jobs, deps, came, move: bool, extra: bool) -> dict:
    """Mixed-integer programming: pick whole shifts so that the work is covered at the lowest cost."""
    from scipy.optimize import Bounds, LinearConstraint, milp        # slow to import, so only when needed
    from scipy.sparse import coo_matrix
    gs, ks = list(groups.items()), list(jobs)
    cost, top, whole, rows, cols, vals, low, high = [], [], [], [], [], [], [], []

    def var(c, ub, integer):
        cost.append(c), top.append(ub), whole.append(int(integer))
        return len(cost) - 1

    def rule(terms, lo, hi):
        for v, a in terms:
            rows.append(len(low)), cols.append(v), vals.append(a)
        low.append(lo), high.append(hi)

    dear = 25 * max((g[3] for g, _ in gs), default=1)   # leaving work uncovered is worse than any shift
    shift, over, work = {}, {}, {}
    for gi, ((dep, n, h, pay, also, skills), who) in enumerate(gs):
        places = [d for d in (dep, *(also if move else ())) if d in deps]
        for d in range(7):
            for p in places:
                if out["departments"][p]["days"][d] > .5 or any(k[0] == p for k in ks):
                    shift[gi, d, p] = var(h * pay * (1 if p == dep else 1.01), len(who), True)
            if mine := [(shift[gi, d, p], 1) for p in places if (gi, d, p) in shift]:
                rule(mine, 0, len(who))                 # one shift a day
        spare = 1 if extra and n < DAYS_A_WEEK and h * (n + 1) <= org.max_week_hours + .01 else 0
        over[gi] = var(h * pay * (org.overtime_rate - 1), len(who) * spare, True)
        rule([(v, 1) for (g, _, _), v in shift.items() if g == gi] + [(over[gi], -1)], 0, len(who) * n)
        for ki, (p, skill) in enumerate(ks):
            if p in places and (not skill or skill in skills):
                for d in range(7):
                    if (gi, d, p) in shift:
                        work[gi, d, ki] = var(0, np.inf, False)
    for (gi, d, p), v in shift.items():
        if mine := [(work[gi, d, ki], 1) for ki, k in enumerate(ks) if k[0] == p and (gi, d, ki) in work]:
            rule(mine + [(v, -gs[gi][0][2])], -np.inf, 0)        # task hours fit inside the shift
    miss, late = {}, {}
    for p in deps:
        rate = came.get(p, 1)
        for d in range(7):
            need = out["departments"][p]["days"][d]
            miss[p, d] = var(dear, np.inf, False)
            rule([(v, gs[g][0][2] * rate) for (g, dd, pp), v in shift.items() if dd == d and pp == p] + [(v, -rate) for (_, dd, ki), v in work.items() if dd == d and ks[ki][0] == p] + [(miss[p, d], 1)], need, np.inf)
    for ki, k in enumerate(ks):
        late[ki] = var(dear * .5, np.inf, False)        # daily work comes before extra tasks
        rule([(v, 1) for (_, _, x), v in work.items() if x == ki] + [(late[ki], 1)], sum(t.hours_required - t.hours_completed for t in jobs[k]), np.inf)
    res = milp(np.array(cost), integrality=whole, bounds=Bounds(0, np.array(top, float)), constraints=LinearConstraint(coo_matrix((vals, (rows, cols)), shape=(len(low), len(cost))).tocsr(), low, high), options={"time_limit": 10, "mip_rel_gap": .002})
    if res.x is None:
        raise RuntimeError("no plan found in time")
    x = res.x
    # Hand the shifts to people: always to whoever has the fewest so far, so equal people get equal weeks.
    load, alloc, left = defaultdict(int), [], {ki: [[t, t.hours_required - t.hours_completed] for t in sorted(jobs[k], key=lambda t: ["urgent", "high", "medium", "low"].index(t.priority))] for ki, k in enumerate(ks)}
    for gi, ((dep, n, h, pay, _, _), who) in enumerate(gs):
        for d in range(7):
            turn = sorted(who, key=lambda e: (load[e.id], e.id))
            for p in dict.fromkeys(k[2] for k in shift if k[0] == gi and k[1] == d):
                count = round(x[shift[gi, d, p]])
                crew, turn = turn[:count], turn[count:]
                todo = {ki: x[v] for (g, dd, ki), v in work.items() if g == gi and dd == d and ks[ki][0] == p and x[v] > .05}
                for e in crew:
                    load[e.id] += 1
                    a, room = {"employee_id": e.id, "department": p, "home": dep, "day": out["days"][d], "hours": h, "overtime": load[e.id] > n, "pay": pay, "tasks": []}, h
                    for ki in todo:
                        for item in left[ki]:
                            take = min(room, todo[ki], item[1])
                            if take > .05:
                                a["tasks"].append([item[0].id, round(take, 2)])
                                room, todo[ki], item[1] = room - take, todo[ki] - take, item[1] - take
                    alloc.append(a)
    need, have = {}, {}
    for p in deps:
        on_tasks = [sum(t[1] for a in alloc if a["department"] == p and a["day"] == day for t in a["tasks"]) for day in out["days"]]
        undone = sum(i[1] for ki, k in enumerate(ks) if k[0] == p for i in left[ki])
        opened = [v > .5 for v in out["departments"][p]["days"]]
        need[p] = [r1(f + t + (undone / (sum(opened) or 1) if o else 0)) for f, t, o in zip(out["departments"][p]["days"], on_tasks, opened)]
        have[p] = [r1((sum(a["hours"] for a in alloc if a["department"] == p and a["day"] == day) - t) * came.get(p, 1) + t) for day, t in zip(out["days"], on_tasks)]
    total = sum(map(sum, need.values()))
    short = sum(max(0, n - h) for p in deps for n, h in zip(need[p], have[p]))
    normal = sum(g[1] * g[2] * len(w) for g, w in gs)
    planned = sum(a["hours"] for a in alloc)
    overtime = sum(a["hours"] for a in alloc if a["overtime"])
    return {"allocations": alloc, "need": need, "have": have, "short_hours": r1(short), "coverage": r1(100 * (1 - short / total)) if total else 100.0, "hours": r1(planned), "overtime_hours": r1(overtime),
            "helper_shifts": sum(a["home"] != a["department"] for a in alloc), "free_hours": r1(normal - planned + overtime), "presence": {k: round(v, 3) for k, v in came.items()},
            "raw_cost": round(sum(a["hours"] * a["pay"] * (org.overtime_rate if a["overtime"] else 1) for a in alloc), 2), "proven": bool(res.status == 0)}


def check_plan(db, org_id: int, plan: dict, rows: list[dict] | None = None) -> list[str]:
    """Independent rule check, from fresh data. `rows` are allocations; an empty answer means no rule is broken."""
    org = db.get(Organisation, org_id)
    staff = {e.id: e for e in db.scalars(select(Employee).where(Employee.org_id == org_id))}
    skills = {t.id: t for t in db.scalars(select(Task).where(Task.org_id == org_id))}
    bad, days, hours = [], set(), defaultdict(float)
    count = defaultdict(int)
    for a in plan["allocations"] if rows is None else rows:
        e = staff.get(a["employee_id"])
        if not e or not e.active:
            bad.append("Someone in the plan no longer works here.")
            continue
        if (e.id, a["day"]) in days:
            bad.append(f"{e.name} has two shifts on {a['day']}.")
        days.add((e.id, a["day"]))
        hours[e.id] += a["hours"]
        count[e.id] += 1
        if a["department"] != e.department and a["department"] not in split(e.also):
            bad.append(f"{e.name} is not listed for work in {a['department']}.")
        for t, _ in a["tasks"]:
            k = skills.get(t)
            if k is None:
                bad.append("A task in the plan no longer exists.")
            elif k.required_skill and A.norm(k.required_skill) not in {A.norm(x) for x in split(e.skills)}:
                bad.append(f"{e.name} does not have the skill {k.required_skill}.")
        if sum(h for _, h in a["tasks"]) > a["hours"] + .1:
            bad.append(f"{e.name} has more task hours than shift hours on {a['day']}.")
    bad += [f"{staff[i].name} would work {h:g} hours, above the limit of {org.max_week_hours:g}." for i, h in hours.items() if h > org.max_week_hours + .1]
    bad += [f"{staff[i].name} has no day off." for i, n in count.items() if n > DAYS_A_WEEK]
    return list(dict.fromkeys(bad))


def saved_shifts(db, org_id: int, plan_id: int) -> list[dict]:
    """The shifts as they really are in the database, put back together from their rows."""
    out: dict = {}
    for a in db.scalars(select(Assignment).where(Assignment.org_id == org_id, Assignment.plan_id == plan_id).order_by(Assignment.id)):
        s = out.setdefault((a.employee_id, a.day, a.department), {"employee_id": a.employee_id, "department": a.department, "day": a.day.isoformat(), "hours": 0.0, "overtime": a.overtime, "tasks": []})
        s["hours"] = round(s["hours"] + a.hours, 2)
        if a.task_id:
            s["tasks"].append([a.task_id, a.hours])
    return list(out.values())
