"""Workforce plan optimiser: a mixed-integer programme solved with HiGHS (scipy).

Decision variable x[e, d, s] = 1 when employee e covers shift s on day d, instead of
their own shift (a move) or on a day off (an extra shift).

It works by lazy constraints. The first solve uses the core rules only (skills,
availability, weekly hours, donor-shift minimums). The Risk agent then checks the result
independently and returns the rule families it broke; the next solve adds them.
"""
from __future__ import annotations
from collections import defaultdict

import numpy as np

from .metrics import SHIFT_HOURS, balance_index, ceil_staff, coverage, simulate_days, skill_match

KINDS = {"minimal_change": "Minimal-change plan", "cost_optimised": "Cost-optimised plan",
         "balanced": "Balanced productivity and wellbeing plan"}
LAZY_RULES = ("min_rest_hours", "max_consecutive_days", "max_changes_per_person", "max_change_share")


def rest_hours(d1, start1, d2, start2) -> float:
    return (d2 * 24 + start2) - (d1 * 24 + start1 + SHIFT_HOURS)


def team_eff(c, emp, team_id) -> float:
    return 1.0 if c["emps"][emp]["team"] == team_id else c["assume"]["cross_team_effectiveness"]


def candidates(c, targets, limits):
    """Every legal single change. Skills and availability are filtered here, so no solve can break them."""
    excluded = set(limits.get("exclude_employees", []))
    slots = c["slots"]
    gaps = {i: s["need"] - sum(team_eff(c, e, s["team"]) for e in s["assigned"]) for i, s in slots.items()}
    short = [i for i, s in slots.items() if s["team"] in targets and gaps[i] > .1]
    spare = {i: len(s["assigned"]) - max(ceil_staff(s["need"]), int(c["rules"]["min_shift_staff"])) for i, s in slots.items()}
    out = []
    for eid, e in c["emps"].items():
        if e["code"] in excluded:
            continue
        ok_team = {t: t == e["team"] or skill_match(e["skills"], c["team_req"].get(t, []))["qualified"] for t in targets}
        for i in short:
            s = slots[i]
            if not ok_team[s["team"]] or s["day"] in e["absent"]:
                continue
            cur = e["days"].get(s["day"])
            if cur is None:
                if limits.get("allow_extra_shifts", True) and e["extra_ok"] and e["avail"][s["day"]] \
                        and e["hours"] + SHIFT_HOURS <= c["rules"]["max_week_hours"]:
                    out.append((eid, s["day"], i, None))
            elif cur != i and spare.get(cur, 0) > 0:
                out.append((eid, s["day"], i, cur))
    return out, {i: gaps[i] for i in short}, spare


def solve(c: dict, kind: str, targets: list[int], enforce: set[str], limits: dict | None = None) -> dict:
    from scipy.optimize import Bounds, LinearConstraint, milp         # loaded on first use: it is slow to import
    from scipy.sparse import lil_matrix
    limits, R = limits or {}, c["rules"]
    cand, gaps, spare = candidates(c, set(targets), limits)
    if not cand:
        return {"actions": [], "note": "No legal change exists for these shifts."}
    enforce = set(enforce) | ({"max_changes_per_person", "min_rest_hours"} if kind == "balanced" else set())
    sl, n, gi = c["slots"], len(cand), list(gaps)
    # Variables: n binary moves, one shortage per short shift, and z = most changes on one person.
    N, zi = n + len(gi) + 1, n + len(gi)
    short_col = {s: n + k for k, s in enumerate(gi)}
    rows, lo, hi = [], [], []

    def add(coefs, low, high):
        rows.append(coefs), lo.append(low), hi.append(high)

    by_ed, by_e, by_slot, by_from = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for j, (e, d, s, f) in enumerate(cand):
        by_ed[e, d].append(j), by_e[e].append(j), by_slot[s].append(j)
        if f is not None:
            by_from[f].append(j)
    for js in by_ed.values():
        add({j: 1 for j in js}, -np.inf, 1)                                 # one shift per person per day
    for f, js in by_from.items():
        add({j: 1 for j in js}, -np.inf, spare[f])                          # donors keep the staff they need
    for s, g in gaps.items():                                               # shortage >= gap - added staff
        add({short_col[s]: 1, **{j: team_eff(c, cand[j][0], sl[s]["team"]) for j in by_slot[s]}}, g, np.inf)
    for e, js in by_e.items():
        extra = [j for j in js if cand[j][3] is None]
        if extra:
            room = int((R["max_week_hours"] - c["emps"][e]["hours"]) // SHIFT_HOURS)
            add({j: 1 for j in extra}, -np.inf, room)
        add({**{j: 1 for j in js}, zi: -1}, -np.inf, 0)
        if "max_changes_per_person" in enforce:
            add({j: 1 for j in js}, -np.inf, R["max_changes_per_person"])
        if "max_change_share" in enforce:                                   # nobody carries an outsized share
            row = {j: -R["max_change_share"] / 100 for j in range(n)}
            for j in js:
                row[j] += 1
            add(row, -np.inf, 0)
        if "min_rest_hours" in enforce:
            _rest_rows(c, e, js, cand, by_ed, add, R["min_rest_hours"])
        if "max_consecutive_days" in enforce and extra:
            _streak_rows(c, e, by_ed, cand, add, int(R["max_consecutive_days"]))
    if limits.get("max_changes") is not None:
        add({j: 1 for j in range(n)}, -np.inf, limits["max_changes"])

    rate = lambda j: c["emps"][cand[j][0]]["rate"]
    extra_cost = np.array([SHIFT_HOURS * rate(j) * R["overtime_multiplier"] if cand[j][3] is None else 0 for j in range(n)] + [0] * (len(gi) + 1))
    if limits.get("max_extra_cost") is not None:
        add({j: extra_cost[j] for j in range(n) if extra_cost[j]}, -np.inf, limits["max_extra_cost"])

    def run(cost, more=(), gap=.02):
        allrows = rows + [m[0] for m in more]
        A = lil_matrix((len(allrows), N))
        for r, coefs in enumerate(allrows):
            for j, v in coefs.items():
                A[r, j] = v
        ub = np.r_[np.ones(n), [max(0, gaps[s]) for s in gi], 7]
        res = milp(cost, constraints=LinearConstraint(A.tocsr(), lo + [m[1] for m in more], hi + [m[2] for m in more]),
                   integrality=np.r_[np.ones(n), np.zeros(len(gi) + 1)], bounds=Bounds(np.zeros(N), ub),
                   options={"mip_rel_gap": gap, "node_limit": 400})   # a node limit, unlike a time limit, is reproducible
        return res

    S = np.zeros(N)
    S[n:zi] = 1
    total_need = sum(sl[i]["need"] for i in sl if sl[i]["team"] in targets)
    base = 1e-3 * np.r_[np.arange(n) / n, np.zeros(len(gi) + 1)]            # stable tie-break
    moves = np.r_[np.ones(n), np.zeros(len(gi) + 1)]
    if kind == "cost_optimised":
        # A shift left short is assumed to be paid for as overtime, so only cheaper cover is worth buying.
        ot = SHIFT_HOURS * R["overtime_multiplier"] * np.mean([e["rate"] for e in c["emps"].values() if e["team"] in targets])
        res = run(extra_cost + ot * S + 2 * moves + base)
    else:
        best = run(S + base)
        if best.x is None:
            return {"actions": [], "note": f"Solver: {best.message}"}
        slack = .12 if kind == "minimal_change" else .02
        cap = max(float(S @ best.x) + .02 * total_need, slack * total_need)
        if kind == "minimal_change":
            obj = moves + base
        else:
            tired = np.array([.6 if c["emps"][cand[j][0]]["avg_hours"] > R["high_load_hours"] else 0 for j in range(n)] + [0] * (len(gi) + 1))
            obj = .3 * moves + tired + base + 6e-4 * extra_cost
            obj[zi] = 4
        res = run(obj, [({short_col[s]: 1 for s in gi}, -np.inf, cap)], .06)
    if res.x is None:
        return {"actions": [], "note": f"Solver: {res.message}"}
    acts = []
    for j in range(n):
        if res.x[j] > .5:
            e, d, s, f = cand[j]
            home = sl[s]["team"] == c["emps"][e]["team"]
            acts.append({"action": "extra_shift" if f is None else "change_shift" if home else "reassign_shift",
                         "employee_id": e, "day": d, "from_shift_id": f, "to_shift_id": s, "task_id": None,
                         "reason": _why(c, e, s, f)})
    acts.sort(key=lambda a: (a["day"], a["to_shift_id"], a["employee_id"]))
    return {"actions": acts, "note": "Solved", "variables": n, "constraints": len(rows)}


def _why(c, e, s, f):
    t = c["teams"][c["slots"][s]["team"]]["name"]
    src = "extra shift on an available day off" if f is None else f"their {c['teams'][c['slots'][f]['team']]['name']} shift has spare cover"
    return f"{t} is short on this shift; {src}; meets the skill requirement"


def _rest_rows(c, e, js, cand, by_ed, add, min_rest):
    emp, slots = c["emps"][e], c["slots"]
    for j in js:
        _, d, s, _ = cand[j]
        start = slots[s]["start"]
        if d == 0 and emp["prev_start"] is not None and rest_hours(-1, emp["prev_start"], 0, start) < min_rest:
            add({j: 1}, 0, 0)
        for nd in (d - 1, d + 1):
            gap = (lambda st: rest_hours(d, start, nd, st) if nd > d else rest_hours(nd, st, d, start))
            for k in by_ed.get((e, nd), []):
                if nd > d and gap(slots[cand[k][2]]["start"]) < min_rest:
                    add({j: 1, k: 1}, -np.inf, 1)
            own = emp["days"].get(nd)
            if own is not None and gap(slots[own]["start"]) < min_rest:
                # Allowed only if that neighbouring shift is itself moved elsewhere.
                add({j: 1, **{k: -1 for k in by_ed.get((e, nd), [])}}, -np.inf, 0)


def _streak_rows(c, e, by_ed, cand, add, limit):
    emp = c["emps"][e]
    for start in range(-emp["prev_streak"], 7 - limit):
        window = range(start, start + limit + 1)
        fixed = sum(1 for d in window if d < 0 or d in emp["days"])
        var = {j: 1 for d in window if d >= 0 for j in by_ed.get((e, d), []) if cand[j][3] is None}
        if var:
            add(var, -np.inf, limit - fixed)


def match_tasks(c, tasks: list[dict], actions: list[dict]) -> tuple[list[dict], list[dict]]:
    """Give unassigned specialist tasks to qualified people who will be on that team this week."""
    on = defaultdict(lambda: defaultdict(int))
    after = apply(c, actions)
    for s in after.values():
        for e in s["assigned"]:
            on[s["team"]][e] += 1
    load, out, unmatched = defaultdict(float), [], []
    for t in sorted(tasks, key=lambda t: (t["due_on"], t["id"])):
        best = None
        for e, shifts in on[t["team_id"]].items():
            m = skill_match(c["emps"][e]["skills"], t["requirements"])
            room = shifts * SHIFT_HOURS * c["assume"]["productive_share"] * .6 - load[e]
            if m["qualified"] and room >= t["est_hours"]:
                key = (load[e], -m["margin"], e)
                best = min(best, (key, e)) if best else (key, e)
        if best:
            load[best[1]] += t["est_hours"]
            out.append({"action": "assign_task", "employee_id": best[1], "day": None, "from_shift_id": None, "to_shift_id": None,
                        "task_id": t["id"], "reason": "Holds the required skill level and certification, with time on shift this week"})
        else:
            unmatched.append(t)
    return out, unmatched


def apply(c, actions) -> dict:
    slots = {i: {**s, "assigned": list(s["assigned"])} for i, s in c["slots"].items()}
    for a in actions:
        if a["action"] == "assign_task":
            continue
        # A person who is not where the plan expects them is reported by the validator, not here.
        if a["from_shift_id"] is not None and a["employee_id"] in slots[a["from_shift_id"]]["assigned"]:
            slots[a["from_shift_id"]]["assigned"].remove(a["employee_id"])
        slots[a["to_shift_id"]]["assigned"].append(a["employee_id"])
    return slots


def evaluate(c, actions, targets, demand=None, missed=(), daily=None) -> dict:
    """Predicted cost and impact of a set of changes. `demand`/`missed` let the simulator reuse it;
    pass a dict as `daily` to collect day-by-day figures per team."""
    slots, demand = apply(c, actions), demand or c["demand"]
    missed, R, A = set(missed), c["rules"], c["assume"]
    p, teams = A["productive_share"], {}
    hours = {e: v["hours"] for e, v in c["emps"].items()}
    changes, extra_cost, extra_hours = defaultdict(int), 0.0, 0
    for a in actions:
        if a["action"] == "assign_task":
            continue
        changes[a["employee_id"]] += 1
        if a["action"] == "extra_shift":
            hours[a["employee_id"]] += SHIFT_HOURS
            extra_hours += SHIFT_HOURS
            extra_cost += SHIFT_HOURS * c["emps"][a["employee_id"]]["rate"] * R["overtime_multiplier"]
    pairs = defaultdict(list)
    for s in slots.values():
        here = [e for e in s["assigned"] if (e, s["day"]) not in missed]
        eff = sum(team_eff(c, e, s["team"]) for e in here)
        t = teams.setdefault(s["team"], {"eff": [0.0] * 7, "heads": [0] * 7})
        t["eff"][s["day"]] += eff
        t["heads"][s["day"]] += len(here)
        pairs[s["team"]].append((s["need"], eff))
    ot_cost, per_team, load = 0.0, {}, []
    for tid, t in teams.items():
        crew = [e for e in c["emps"].values() if e["team"] == tid]
        cap = sum(max(0, R["max_week_hours"] - hours[i]) for i, e in c["emps"].items() if e["team"] == tid)
        r = simulate_days(demand[tid], t["eff"], t["heads"], c["backlog"][tid], p, R["max_ot_day"], cap)
        if daily is not None:
            daily[tid] = r["days"]
        cost = r["overtime"] * float(np.mean([e["rate"] for e in crew])) * R["overtime_multiplier"]
        ot_cost += cost
        util = 100 * sum(demand[tid]) / max(1e-9, sum(t["eff"]) * SHIFT_HOURS * p)
        load.append(util)
        per_team[tid] = {"team": c["teams"][tid]["name"], "department": c["teams"][tid]["dept"], "coverage": coverage(pairs[tid]),
                         "overtime_hours": round(r["overtime"], 1), "end_backlog": round(r["end_backlog"], 1), "utilisation": round(util, 1),
                         "demand": round(sum(demand[tid]), 1), "overtime_cost": round(cost)}
    paid = sum(e["hours"] * e["rate"] for e in c["emps"].values())
    tgt = [p2 for t in targets for p2 in pairs[t]]
    n = sum(changes.values())
    return {
        "changes": n, "people_affected": len(changes), "max_changes_one_person": max(changes.values(), default=0),
        "reassignments": sum(a["action"] == "reassign_shift" for a in actions), "shift_changes": sum(a["action"] == "change_shift" for a in actions),
        "extra_shifts": extra_hours // SHIFT_HOURS, "tasks_assigned": sum(a["action"] == "assign_task" for a in actions),
        "hours_redistributed": n * SHIFT_HOURS,
        "coverage_affected": coverage(tgt), "coverage_overall": coverage([x for v in pairs.values() for x in v]),
        "overtime_hours": round(sum(t["overtime_hours"] for t in per_team.values()), 1),
        "overtime_cost": round(ot_cost), "extra_shift_cost": round(extra_cost), "roster_cost": round(paid),
        "labour_cost": round(paid + extra_cost + ot_cost), "added_cost": round(extra_cost + ot_cost),
        "end_backlog": round(sum(t["end_backlog"] for t in per_team.values()), 1),
        "balance_index": balance_index(load), "people_near_limit": sum(h >= R["max_week_hours"] for h in hours.values()),
        "per_team": {str(k): v for k, v in per_team.items()}}


WEIGHTS = {"coverage": 40, "overtime": 20, "cost": 20, "wellbeing": 20}


def score(m: dict, base: dict, rules: dict) -> dict:
    """0-100, transparent weights. Each part is measured against doing nothing."""
    gap = max(1e-9, 100 - base["coverage_affected"])
    clamp = lambda x: max(0.0, min(1.0, x))
    parts = {"coverage": clamp((m["coverage_affected"] - base["coverage_affected"]) / gap),
             "overtime": clamp(1 - m["overtime_hours"] / base["overtime_hours"]) if base["overtime_hours"] else 1.0,
             # Money spent is weighed against the work it stops from piling up.
             "cost": clamp(1 - m["added_cost"] / max(1, 2 * base["added_cost"])),
             "wellbeing": clamp(1 - .5 * m["max_changes_one_person"] / 7 - .5 * (m["extra_shifts"] + m["overtime_hours"] / 8) / max(1, m["changes"] + m["overtime_hours"] / 8))}
    return {"total": round(sum(WEIGHTS[k] * v for k, v in parts.items()), 1), "parts": {k: round(WEIGHTS[k] * v, 1) for k, v in parts.items()}, "weights": WEIGHTS}
