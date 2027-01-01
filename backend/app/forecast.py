"""Demand forecasting: three simple, explainable methods chosen by backtest."""
from __future__ import annotations
import numpy as np


def _weekday_factors(y: np.ndarray, wd: np.ndarray) -> np.ndarray:
    """Average ratio of each weekday to its own 7-day window mean."""
    ratios = [[] for _ in range(7)]
    for start in range(len(y) % 7, len(y), 7):
        block, days = y[start:start + 7], wd[start:start + 7]
        m = block.mean()
        if len(block) == 7 and m > 0:
            for v, d in zip(block, days):
                ratios[d].append(v / m)
    f = np.array([np.mean(r) if r else 1.0 for r in ratios])
    return f * 7 / f.sum() if f.sum() else np.ones(7)


def _level_forecast(y, wd, fwd, trend: bool):
    f = _weekday_factors(y, wd)
    open_day = f[wd] > 0.05
    s = y[open_day] / f[wd][open_day]
    if len(s) == 0:
        return np.zeros(len(fwd))
    level, slope, a, b, phi = float(s[:7].mean()), 0.0, 0.35, 0.10, 0.80
    for v in s:
        prev = level
        level = a * v + (1 - a) * (level + (phi * slope if trend else 0))
        if trend:
            slope = b * (level - prev) + (1 - b) * phi * slope
    out, damp = [], 0.0
    for h, d in enumerate(fwd):
        damp += phi ** (h + 1) if trend else 0
        out.append(max(0.0, (level + damp * slope) * f[d]))
    return np.array(out)


METHODS = {
    "Same day last week": lambda y, wd, fwd: np.array([y[-7:][list(wd[-7:]).index(d)] for d in fwd]),
    "Weekday pattern × recent level": lambda y, wd, fwd: _level_forecast(y, wd, fwd, False),
    "Weekday pattern × damped trend": lambda y, wd, fwd: _level_forecast(y, wd, fwd, True),
}


def forecast(history: list[float], weekdays: list[int], future_weekdays: list[int], bias: float = 1.0) -> dict:
    """Backtest each method on recent 7-day windows, use the best one.

    Returns demand with an 80% range taken from the size of its own past errors.
    WAPE = sum of absolute errors / sum of actual demand.
    """
    y, wd = np.asarray(history, float), np.asarray(weekdays, int)
    if len(y) < 35:
        raise ValueError("at least 35 days of history are required")
    h, scores = 7, {}
    for name, fn in METHODS.items():
        err, tot, rel = 0.0, 0.0, []
        for back in (h, h + 4, 2 * h, 3 * h):
            cut = len(y) - back
            pred, act = fn(y[:cut], wd[:cut], wd[cut:cut + h]), y[cut:cut + h]
            err += np.abs(pred - act).sum()
            tot += act.sum()
            rel += [abs(p - a) / a for p, a in zip(pred, act) if a > 0]
        scores[name] = (err / tot if tot else 0.0, float(np.quantile(rel, .8)) if rel else 0.0)
    best = min(scores, key=lambda k: scores[k][0])
    wape, spread = scores[best]
    demand = METHODS[best](y, wd, np.asarray(future_weekdays, int)) * bias
    return {"method": best, "wape": round(float(wape), 4),
            "backtest": {k: round(float(v[0]), 4) for k, v in scores.items()},
            "demand": [round(float(d), 2) for d in demand],
            "low": [round(float(d * max(0, 1 - spread)), 2) for d in demand],
            "high": [round(float(d * (1 + spread)), 2) for d in demand]}
