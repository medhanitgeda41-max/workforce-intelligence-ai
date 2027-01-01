"""Deterministic workforce arithmetic. No database, no LLM: easy to test."""
from __future__ import annotations
import math

SHIFT_HOURS = 8
PRODUCTIVE_SHARE = 0.8125                          # productive share of a paid hour
START_HOUR = {"Morning": 7, "Afternoon": 14, "Night": 22}


def gini(values: list[float]) -> float:
    v = sorted(max(0.0, float(x)) for x in values)
    n, s = len(v), sum(v)
    if n == 0 or s == 0:
        return 0.0
    return sum((2 * (i + 1) - n - 1) * x for i, x in enumerate(v)) / (n * s)


def balance_index(utilisations: list[float]) -> float:
    """100 = every team equally loaded, 0 = all load on one team."""
    return round(100 * (1 - gini(utilisations)), 1)


def staff_needed(hours: float, productive_share: float) -> float:
    """People required on one 8-hour shift to deliver `hours` of work."""
    return hours / (SHIFT_HOURS * productive_share) if hours > 0 else 0.0


def coverage(pairs: list[tuple[float, float]]) -> float:
    """Percent of required staff actually rostered. Surplus on one shift never hides a gap on another."""
    need = sum(n for n, _ in pairs)
    return round(100 * sum(min(n, a) for n, a in pairs) / need, 1) if need else 100.0


def skill_match(have: dict[int, tuple[int, bool]], need: list[dict]) -> dict:
    """Compare {skill_id: (level, certified)} with [{skill_id, min_level, certification_required}]."""
    missing, margin = [], 0
    for r in need:
        level, cert = have.get(r["skill_id"], (0, False))
        if level < r["min_level"]:
            missing.append({"skill_id": r["skill_id"], "reason": f"level {level} < {r['min_level']}"})
        elif r.get("certification_required") and not cert:
            missing.append({"skill_id": r["skill_id"], "reason": "certification missing"})
        else:
            margin += level - r["min_level"]
    return {"qualified": not missing, "missing": missing, "margin": margin}


def simulate_days(demand: list[float], staff: list[float], heads: list[int], start_backlog: float,
                  productive_share: float, ot_per_person_day: float, ot_week_cap: float) -> dict:
    """Run a team's queue day by day.

    Work first uses rostered hours, then overtime up to the caps; whatever is left
    is tomorrow's backlog. The same function produces predictions (forecast demand)
    and measurements (actual demand), so the two are comparable.
    """
    backlog, ot_left = start_backlog, ot_week_cap
    days = []
    for dem, eff, n in zip(demand, staff, heads):
        cap = eff * SHIFT_HOURS * productive_share
        work = backlog + dem
        regular = min(work, cap)
        rest = work - regular
        ot = min(rest / productive_share, n * ot_per_person_day, max(ot_left, 0.0))
        ot_left -= ot
        backlog = max(0.0, rest - ot * productive_share)
        days.append({"demand": dem, "capacity": cap, "completed": work - backlog,
                     "backlog": backlog, "overtime": ot})
    return {"days": days, "overtime": sum(d["overtime"] for d in days),
            "end_backlog": backlog, "completed": sum(d["completed"] for d in days)}


def overtime_cost(hours: float, rate: float, multiplier: float) -> float:
    return hours * rate * multiplier


def ceil_staff(x: float) -> int:
    return math.ceil(x - 1e-6)
