"""Independent plan checks. Written separately from the optimiser on purpose: it shares no
constraint code with it, so a modelling mistake there is still caught here.
These are configurable DEMO rules, not legal advice."""
from __future__ import annotations
from collections import Counter, defaultdict
import math


def validate(c: dict, actions: list[dict], tasks: dict[int, dict], before: dict, after: dict) -> dict:
    R, emps, slots = c["rules"], c["emps"], c["slots"]
    checks = []

    def check(key, label, problems, ok, severity="fail", lazy=None):
        checks.append({"key": key, "label": label, "passed": not problems, "severity": severity if problems else "ok",
                       "detail": "; ".join(problems[:4]) + (f"; and {len(problems) - 4} more" if len(problems) > 4 else "") if problems else ok,
                       "count": len(problems), "rule": lazy})

    moves = [a for a in actions if a["action"] != "assign_task"]
    week = {e: dict(v["days"]) for e, v in emps.items()}
    clash, avail, qual = [], [], []
    seen = Counter((a["employee_id"], a["day"]) for a in moves)
    for a in moves:
        e, d, code = emps[a["employee_id"]], a["day"], emps[a["employee_id"]]["code"]
        if e["days"].get(d) != a["from_shift_id"] or seen[a["employee_id"], d] > 1:
            clash.append(f"{code} roster on day {d + 1} does not match the plan")
        if slots[a["to_shift_id"]]["day"] != d:
            clash.append(f"{code} target shift is on another day")
        if d in e["absent"] or (a["from_shift_id"] is None and not (e["avail"][d] and e["extra_ok"])):
            avail.append(f"{code} is not available on day {d + 1}")
        team = slots[a["to_shift_id"]]["team"]
        if team != e["team"]:
            for r in c["team_req"].get(team, []):
                if e["skills"].get(r["skill_id"], (0, False))[0] < r["min_level"]:
                    qual.append(f"{code} lacks a required skill for {c['teams'][team]['name']}")
                    break
        week[a["employee_id"]][d] = a["to_shift_id"]
    for a in actions:
        if a["action"] == "assign_task":
            e, t = emps[a["employee_id"]], tasks.get(a["task_id"])
            if t is None or t.get("assignee_id"):
                clash.append(f"task {a['task_id']} is no longer unassigned")
                continue
            for r in t["requirements"]:
                lv, cert = e["skills"].get(r["skill_id"], (0, False))
                if lv < r["min_level"] or (r["certification_required"] and not cert):
                    qual.append(f"{e['code']} is not qualified for {t['code']}")
    check("conflicts", "No shift conflicts or double bookings", clash, "Every change matches the current roster")
    check("availability", "People are available", avail, "Nobody is scheduled during an absence or an unavailable day")
    check("qualifications", "Skills and certifications", qual, "Every person meets the skill rule for their new work")

    hours, rest, streak = [], [], []
    touched = {a["employee_id"] for a in moves}
    for eid in sorted(touched):
        e, days = emps[eid], week[eid]
        if 8 * len(days) > R["max_week_hours"]:
            hours.append(f"{e['code']} would have {8 * len(days)} hours")
        prev = (-1, e["prev_start"]) if e["prev_start"] is not None else None
        run = longest = e["prev_streak"]
        for d in range(7):
            if d in days:
                st = slots[days[d]]["start"]
                if prev and prev[0] == d - 1:
                    gap = 24 + st - (prev[1] + 8)
                    if gap < R["min_rest_hours"]:
                        rest.append(f"{e['code']} would have {gap} hours of rest before day {d + 1}")
                prev, run = (d, st), run + 1
                longest = max(longest, run)
            else:
                run = 0
        if longest > R["max_consecutive_days"]:
            streak.append(f"{e['code']} would work {longest} days in a row")
    check("max_week_hours", f"At most {R['max_week_hours']:.0f} scheduled hours a week", hours, "All affected people are within the limit")
    check("min_rest_hours", f"At least {R['min_rest_hours']:.0f} hours of rest between shifts", rest, "Rest is respected for all affected people", lazy="min_rest_hours")
    check("max_consecutive_days", f"At most {R['max_consecutive_days']:.0f} working days in a row", streak, "No one exceeds the limit", lazy="max_consecutive_days")

    count = defaultdict(int)
    for s in slots.values():
        count[s["id"]] = len(s["assigned"])
    for a in moves:
        count[a["to_shift_id"]] += 1
        if a["from_shift_id"] is not None:
            count[a["from_shift_id"]] -= 1
    low = []
    for sid in {a["from_shift_id"] for a in moves if a["from_shift_id"] is not None}:
        s, floor = slots[sid], max(math.ceil(slots[sid]["need"] - 1e-6), R["min_shift_staff"])
        if count[sid] < min(floor, len(s["assigned"])):
            low.append(f"{c['teams'][s['team']]['name']} {s['type']} on day {s['day'] + 1} would have {count[sid]}, needs {floor:.0f}")
    check("min_staffing", "Teams that lend people stay covered", low, "Every lending shift keeps the staff it needs")

    per = Counter(a["employee_id"] for a in moves)
    heavy = [f"{emps[e]['code']} has {n} changes" for e, n in sorted(per.items()) if n > R["max_changes_per_person"]]
    check("max_changes_per_person", f"At most {R['max_changes_per_person']:.0f} schedule changes per person", heavy, "Disruption per person is within the limit", lazy="max_changes_per_person")
    lim = R["max_change_share"] / 100
    share = [f"{emps[e]['code']} carries {100 * n / len(moves):.0f}% of all changes" for e, n in sorted(per.items())
             if len(moves) >= 1 / lim and n > lim * len(moves) + 1e-9]
    check("max_change_share", "Fair spread of changes", share, "No one carries an outsized share", lazy="max_change_share")
    worse = [] if after["coverage_affected"] > before["coverage_affected"] or not before["coverage_affected"] < 100 else ["Coverage does not improve"]
    check("effect", "Plan improves coverage", worse, f"{before['coverage_affected']}% to {after['coverage_affected']}% in the affected teams")

    # Warnings never block a plan; the manager sees them.
    tired = [f"{emps[a['employee_id']]['code']} already averages {emps[a['employee_id']]['avg_hours']:.0f} hours a week"
             for a in moves if a["action"] == "extra_shift" and emps[a["employee_id"]]["avg_hours"] > R["high_load_hours"]]
    check("high_load", "Extra shifts avoid heavily loaded people", tired, "No heavily loaded person gets an extra shift", "warning")
    gaps = [f"{v['team']} still has {v['coverage']}% coverage" for v in after["per_team"].values() if v["coverage"] < R["coverage_alert_pct"]]
    check("remaining_gap", "Remaining coverage gaps", gaps, "No team is left below the alert level", "warning")
    budget = []
    for dep, limit in c["budgets"].items():
        if limit is None:
            continue
        spend = sum(e["hours"] * e["rate"] for e in emps.values() if c["teams"][e["team"]]["dept"] == dep) \
            + sum(v["overtime_cost"] for v in after["per_team"].values() if v["department"] == dep) \
            + sum(8 * emps[a["employee_id"]]["rate"] * R["overtime_multiplier"] for a in moves if a["action"] == "extra_shift" and c["teams"][slots[a["to_shift_id"]]["team"]]["dept"] == dep)
        if spend > limit:
            budget.append(f"{dep} would be {spend - limit:,.0f} AED over its weekly budget")
    check("budget", "Department weekly budgets", budget, "All departments with a known budget stay within it", "warning")
    missing = [f"{e['code']} has no skill records" for e in (emps[i] for i in touched) if not e["skills"]]
    check("data_quality", "Records behind this plan are complete", missing, "No missing records for affected people", "warning")

    failed = [x for x in checks if x["severity"] == "fail"]
    return {"passed": not failed, "checks": checks, "warnings": [x for x in checks if x["severity"] == "warning"],
            "enforce": sorted({x["rule"] for x in failed if x["rule"]}),
            "blocking": [x["key"] for x in failed if not x["rule"]],
            "required_changes": [f"{x['label']}: {x['detail']}" for x in failed]}
