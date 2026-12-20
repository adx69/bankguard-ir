"""Monitoring, backtesting and chart geometry: read-only, prior-only, and honest about what they measure."""

from contextlib import closing

import pytest

from bankguard.analytics import backtest, drift, summary
from bankguard.core import db
from bankguard.core.settings import load_config
from bankguard.web import charts
from helpers import dispute, ev, habit, make_case, takeover


def test_psi_is_zero_for_identical_populations_and_large_for_a_shift():
    assert drift.psi(list(range(100)), list(range(100)), 10) == 0
    assert drift.psi(list(range(100)), list(range(60, 160)), 10) > 0.25
    assert drift.psi([], [1.0], 10) is None


def test_psi_sees_a_flag_that_was_never_set_in_the_reference():
    assert drift.psi([0.0] * 200, [0.0] * 180 + [1.0] * 20, 10) > 0.25


def test_drift_bands_come_from_the_config():
    cfg = load_config("analytics")["monitoring"]
    assert drift.band(cfg["psi_moderate"] - 0.001, cfg) == "stable"
    assert drift.band(cfg["psi_moderate"], cfg) == "moderate"
    assert drift.band(cfg["psi_major"], cfg) == "major"
    assert drift.band(None, cfg) == "unavailable"


def test_monitoring_without_a_model_says_why(tmp_path):
    settings, _ = make_case(tmp_path, *habit(), *takeover(), dispute())
    with closing(db.connect(settings.db_path)) as conn:
        m = drift.monitor(conn, None, "No trained model")
    assert m.problem == "No trained model" and m.features == []


def burst(user: str, at: float, fails: int) -> list:
    return [ev("login_failure", at + i, user, session_id=f"S-{user}-{at}", device_id="D-x", ip="203.0.113.9")
            for i in range(fails)]


@pytest.fixture
def stored(tmp_path):
    events = habit() + burst("U1", 100, 5) + habit("U2") + burst("U2", 200, 7)
    settings, _ = make_case(tmp_path, *events, *takeover(), dispute())
    return settings


def test_backtest_parse_keeps_types_and_bounds():
    values, problems = backtest.parse("auth.failed_burst", {"threshold": "6", "window_minutes": ""})
    assert values == {"threshold": 6, "window_minutes": 15} and not problems and isinstance(values["threshold"], int)
    _, problems = backtest.parse("auth.failed_burst", {"threshold": "6.5"})
    assert problems and "whole number" in problems[0]
    _, problems = backtest.parse("auth.failed_burst", {"threshold": "400"})
    assert problems and "outside" in problems[0]
    assert "points" not in backtest.tunable("auth.failed_burst") and "title" not in backtest.tunable("auth.failed_burst")


def test_backtest_shows_alerts_a_stricter_threshold_removes(stored):
    with closing(db.connect(stored.db_path)) as conn:
        same = backtest.run(conn, "auth.failed_burst", backtest.tunable("auth.failed_burst"))
        strict = backtest.run(conn, "auth.failed_burst", {"threshold": 7, "window_minutes": 15})
        stored_alerts = conn.execute("SELECT COUNT(*) FROM alerts WHERE rule_id='auth.failed_burst'").fetchone()[0]
    assert same.added_total == same.removed_total == 0 and same.current.alerts == same.variant.alerts
    assert strict.variant.alerts < strict.current.alerts and strict.removed_total == strict.current.alerts - strict.variant.alerts
    assert (strict.current.customers, strict.variant.customers) == (2, 1)  # U1's burst of 5 no longer qualifies
    assert "U1" in {x.alert.user_id for x in strict.removed}
    with closing(db.connect(stored.db_path)) as conn:  # nothing was saved
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE rule_id='auth.failed_burst'").fetchone()[0] == stored_alerts


def test_summary_counts_match_the_tables(stored):
    with closing(db.connect(stored.db_path)) as conn:
        s = summary.summary(conn, "all")
        assert s.incidents == conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
        assert s.alerts == conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    assert sum(n for _, n in s.score_bins) == s.incidents and sum(n for _, n, _ in s.per_day) == s.incidents


def test_columns_cap_bar_width_and_draw_nothing_for_zero():
    c = charts.columns(["a", "b", "c"], [("n", [0.0, 5.0, 10.0])])
    assert len(c.marks) == 2 and [v.text for v in c.values] == ["10"]  # only the peak is labelled
    assert c.rows == [["a", "0"], ["b", "5"], ["c", "10"]]
    wide = charts.columns(["a"], [("n", [3.0])], width=2000)
    xs = [float(t.split(",")[0]) for t in wide.marks[0].path.replace("M", "").replace("V", " ").split()[:1]]
    left, right = xs[0], float(wide.marks[0].path.split("H")[1].split("Q")[0]) + 4
    assert right - left <= 24


def test_stacked_columns_reach_the_total_and_list_it():
    c = charts.columns(["a"], [("x", [1.0]), ("y", [3.0])], stacked=True)
    assert [m.cls for m in c.marks] == ["s1", "s2"] and "Q" in c.marks[1].path and "Q" not in c.marks[0].path
    assert c.columns[-1] == "Total" and c.rows == [["a", "1", "3", "4"]]


@pytest.mark.parametrize("top, expected", [(7, (8, 2)), (44, (60, 20)), (0.287, (0.3, 0.1)), (0, (1.0, 0.25))])
def test_nice_axis_steps(top, expected):
    got = charts.nice(top)
    assert got == pytest.approx(expected)
