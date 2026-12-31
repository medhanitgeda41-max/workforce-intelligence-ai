"""Pure calculations: no database."""
import numpy as np
import pytest

from app.engine import metrics as M
from app.engine.forecast import forecast


def test_balance_index():
    assert M.balance_index([80, 80, 80]) == 100
    assert M.balance_index([0, 0, 90]) == pytest.approx(33.3, abs=.1)


def test_surplus_never_hides_a_gap():
    assert M.coverage([(4, 2), (2, 6)]) == pytest.approx(66.7, abs=.1)
    assert M.coverage([]) == 100


def test_staff_needed():
    assert M.staff_needed(65, .8125) == pytest.approx(10)
    assert M.staff_needed(0, .8125) == 0


def test_skill_match_level_and_certificate():
    need = [{"skill_id": 1, "min_level": 3, "certification_required": True}]
    assert M.skill_match({1: (4, True)}, need)["qualified"]
    assert not M.skill_match({1: (4, False)}, need)["qualified"]
    assert not M.skill_match({1: (2, True)}, need)["qualified"]
    assert not M.skill_match({}, need)["qualified"]


def test_overtime_respects_both_caps_and_work_is_conserved():
    r = M.simulate_days([100, 100], [10, 10], [10, 10], 0, .8125, 2, 25)
    assert r["days"][0]["overtime"] == 20 and r["days"][1]["overtime"] == 5
    assert r["completed"] + r["end_backlog"] == pytest.approx(200)


def test_no_overtime_when_capacity_is_enough():
    r = M.simulate_days([50], [10], [10], 0, .8125, 2, 100)
    assert r["overtime"] == 0 and r["end_backlog"] == 0


def test_overtime_cost():
    assert M.overtime_cost(10, 40, 1.25) == 500


def test_forecast_learns_a_weekly_pattern():
    pattern = [100, 90, 80, 80, 80, 40, 40]
    f = forecast(pattern * 12, list(range(7)) * 12, list(range(7)))
    assert np.allclose(f["demand"], pattern, rtol=.02) and f["wape"] < .02


def test_forecast_picks_the_lowest_backtest_error_and_applies_bias():
    rng = np.random.default_rng(1)
    y = [100 + rng.normal(0, 4) for _ in range(84)]
    a, b = (forecast(y, list(range(7)) * 12, list(range(7)), x) for x in (1.0, 1.1))
    assert a["backtest"][a["method"]] == min(a["backtest"].values())
    assert np.allclose(np.array(b["demand"]), np.array(a["demand"]) * 1.1, atol=.02)
    assert all(lo <= d <= hi for lo, d, hi in zip(a["low"], a["demand"], a["high"]))


def test_forecast_handles_closed_days_and_short_history():
    f = forecast([50, 50, 50, 50, 50, 0, 0] * 12, list(range(7)) * 12, list(range(7)))
    assert f["demand"][5] == f["demand"][6] == 0
    with pytest.raises(ValueError):
        forecast([1] * 10, [0] * 10, [0])
