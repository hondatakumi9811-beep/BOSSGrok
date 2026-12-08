#!/usr/bin/env python3
"""03:00 UTC の遅れ判定。Issue は作らない。"""
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from late_bar import due_bar, has_decision


def main():
    assert due_bar(dt.datetime(2026, 12, 8, 2, 59, tzinfo=dt.timezone.utc)) is None
    assert due_bar(dt.datetime(2026, 12, 8, 3, 0, tzinfo=dt.timezone.utc)) == "2026-12-07"
    assert due_bar(dt.datetime(2026, 12, 8, 18, 55, tzinfo=dt.timezone.utc)) == "2026-12-07"
    home = Path(tempfile.mkdtemp(prefix="late-"))
    log = home / "decisions.jsonl"
    log.write_text(json.dumps({"bar_utc": "2026-12-06", "action": "HOLD"}) + "\n")
    assert has_decision("2026-12-07", log) is False
    assert has_decision("2026-12-06", log) is True
    print("test_late_bar ok")


if __name__ == "__main__":
    main()
