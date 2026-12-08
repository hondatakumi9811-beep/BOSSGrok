#!/usr/bin/env python3
"""週次報告の遅れ計算。ネットワークは使わない。"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from weekly_report import delay_minutes, median, scheduled_at


def main():
    assert scheduled_at("2026-12-05") == dt.datetime(2026, 12, 6, 0, 10, tzinfo=dt.timezone.utc)
    run = dt.datetime(2026, 12, 6, 7, 16, 28, tzinfo=dt.timezone.utc)
    late = delay_minutes(run, "2026-12-05")
    assert abs(late - (7 * 60 + 6 + 28 / 60)) < 1e-9
    assert late > 120 and late < 720
    assert median([10, 30, 50]) == 30
    assert median([10, 40]) == 25
    assert sum(1 for x in (10, 130, 800) if x > 120) == 2
    assert sum(1 for x in (10, 130, 800) if x > 720) == 1
    print("test_weekly_metrics ok")


if __name__ == "__main__":
    main()
