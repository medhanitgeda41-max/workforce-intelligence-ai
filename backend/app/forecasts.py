"""The forecast for every team, and the proof that it works on this company's own past.

Proof 1 (right after an upload): the newest real week is hidden, the forecast is made from the days
before it, and the two are compared. Proof 2 (after the next upload): the forecast made earlier is
compared with the week that has really happened since.
"""
from collections import defaultdict
from datetime import timedelta

from . import context, db
from .engine.forecast import forecast

WEEK = 7
MIN_HISTORY = 35


def history(conn=None) -> dict[int, dict]:
    out: dict = defaultdict(lambda: {"name": "", "dates": [], "hours": []})
    for r in db.q("SELECT w.team_id,t.name,w.work_date,w.demand_hours::float d FROM workload_records w JOIN teams t ON t.id=w.team_id WHERE w.run_id='' ORDER BY w.team_id,w.work_date", conn=conn):
        o = out[r["team_id"]]
        o["name"] = r["name"]
        o["dates"].append(r["work_date"])
        o["hours"].append(r["d"])
    return dict(out)


def error(forecast_hours, real_hours) -> float:
    """Sum of the daily misses divided by the real work, in percent."""
    total = sum(real_hours)
    return round(100 * sum(abs(f - r) for f, r in zip(forecast_hours, real_hours)) / total, 1) if total else 0.0


def hidden_week(h: dict) -> dict | None:
    """Forecast the newest known week without looking at it."""
    y, days = h["hours"], h["dates"]
    if len(y) < MIN_HISTORY + WEEK:
        return None
    old, real, when = y[:-WEEK], y[-WEEK:], days[-WEEK:]
    f = forecast(old, [d.weekday() for d in days[:-WEEK]], [d.weekday() for d in when])
    return {"days": [{"date": d, "forecast": a, "real": round(b, 2)} for d, a, b in zip(when, f["demand"], real)],
            "forecast_total": round(sum(f["demand"]), 1), "real_total": round(sum(real), 1), "error_pct": error(f["demand"], real), "simple_error_pct": error(old[-WEEK:], real)}


def live() -> dict:
    """Everything the Forecast page shows. Calculated from the stored records on each request."""
    a = context.anchor()
    ahead, out = [a + timedelta(days=i) for i in range(WEEK)], []
    c = context.load()
    for t, h in history().items():
        f = forecast(h["hours"], [d.weekday() for d in h["dates"]], [d.weekday() for d in ahead])
        out.append({"team_id": t, "team": h["name"], "method": f["method"], "typical_error_pct": round(100 * f["wape"], 1), "methods": {k: round(100 * v, 1) for k, v in f["backtest"].items()},
                    "history": [{"date": d, "hours": x} for d, x in list(zip(h["dates"], h["hours"]))[-28:]],
                    "forecast": [{"date": d, "hours": x, "low": lo, "high": hi} for d, x, lo, hi in zip(ahead, f["demand"], f["low"], f["high"])],
                    "total": round(sum(f["demand"]), 1), "last_week": round(sum(h["hours"][-WEEK:]), 1), "proof": hidden_week(h)})
    context.set_need(c, {t["team_id"]: [x["hours"] for x in t["forecast"]] for t in out})
    for t in out:
        mine = [s for s in c["slots"].values() if s["team"] == t["team_id"]]
        need, have = sum(s["need"] for s in mine), sum(min(s["need"], len(s["assigned"])) for s in mine)
        t |= {"needed_shifts": round(need, 1), "planned_shifts": sum(len(s["assigned"]) for s in mine), "missing_shifts": round(need - have, 1), "coverage": round(100 * have / need, 1) if need else 100.0}
    proofs = [t["proof"] for t in out if t["proof"]]
    real = sum(p["real_total"] for p in proofs)
    return {"week_start": a, "teams": out, "past": past_checks(),
            "proof": {"error_pct": round(sum(p["error_pct"] * p["real_total"] for p in proofs) / real, 1), "simple_error_pct": round(sum(p["simple_error_pct"] * p["real_total"] for p in proofs) / real, 1),
                      "forecast_total": round(sum(p["forecast_total"] for p in proofs), 1), "real_total": round(real, 1)} if real else None}


def past_checks() -> list[dict]:
    return db.q("SELECT week_start,team,forecast_hours::float forecast,actual_hours::float real,error_pct::float error_pct FROM forecast_checks ORDER BY week_start DESC,team LIMIT 200")


def compare(new_work: dict[str, dict], conn) -> int:
    """Called with the next upload, before the old records go: how good was the forecast made from them?"""
    st = conn.execute("SELECT anchor_date a FROM demo_state WHERE mode='uploaded'").fetchone()
    if not st:
        return 0
    ahead, n = [st["a"] + timedelta(days=i) for i in range(WEEK)], 0
    by_name = {k.casefold(): v for k, v in new_work.items()}
    for h in history(conn).values():
        new = by_name.get(h["name"].casefold())
        if not new or max(new) < ahead[-1]:
            continue                                                       # that week is not over in the new file
        f = forecast(h["hours"], [d.weekday() for d in h["dates"]], [d.weekday() for d in ahead])["demand"]
        if any(x > 0 and d not in new for x, d in zip(f, ahead)):
            continue                                                       # a working day is missing: no fair comparison
        real = [new[d][0] if d in new else 0.0 for d in ahead]
        conn.execute("INSERT INTO forecast_checks(week_start,team,forecast_hours,actual_hours,error_pct) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (week_start,team) DO UPDATE SET forecast_hours=EXCLUDED.forecast_hours,actual_hours=EXCLUDED.actual_hours,error_pct=EXCLUDED.error_pct",
                     (ahead[0], h["name"], round(sum(f), 2), round(sum(real), 2), error(f, real)))
        n += 1
    return n
