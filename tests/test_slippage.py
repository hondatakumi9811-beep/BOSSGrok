#!/usr/bin/env python3
"""約定ずれの計算。ネットワークは使わない。バックテストの約定は翌足の始値。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from weekly_report import (
    assumed_backtest_fill,
    candle_open_at,
    drift_from_assumption,
    drift_summary,
)


def test_fill_is_next_open_not_signal_close():
    signal_close = 7_332_087.0
    next_open = 7_333_863.0
    assert assumed_backtest_fill(next_open, signal_close) == next_open
    assert assumed_backtest_fill(next_open, signal_close) != signal_close
    print("test_fill_is_next_open_not_signal_close ok")


def test_drift_and_summary():
    diff, pct = drift_from_assumption(100.0, 103.0)
    assert diff == 3.0
    assert abs(pct - 3.0) < 1e-9
    summary = drift_summary([10.0, -4.0, 6.0])
    assert summary["mean"] == 4.0
    assert abs(summary["mean_abs"] - (20.0 / 3.0)) < 1e-9
    assert summary["max_abs"] == 10.0
    assert drift_summary([]) is None
    print("test_drift_and_summary ok")


def test_candle_open_at_run_time():
    # 1分足。実行は最初の足の途中。
    rows = [
        ["100", "110", "90", "105", "1", 1_000_000],
        ["200", "210", "190", "205", "1", 1_060_000],
    ]
    assert candle_open_at(rows, 1_030_000, 60_000) == 100.0
    assert candle_open_at(rows, 1_060_000, 60_000) == 200.0
    assert candle_open_at(rows, 1_200_000, 60_000) is None
    print("test_candle_open_at_run_time ok")


if __name__ == "__main__":
    test_fill_is_next_open_not_signal_close()
    test_drift_and_summary()
    test_candle_open_at_run_time()
    print("ALL_SLIPPAGE_TESTS_OK")
