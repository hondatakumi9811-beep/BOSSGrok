#!/usr/bin/env python3
"""停止フラグ。実リポジトリの state/ は使わない。"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DAY = 86_400_000


def _env(home: Path):
    env = os.environ.copy()
    env["BTC_TREND_HOME"] = str(home)
    env["BTC_TREND_NO_ISSUE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("GITHUB_ACTIONS", None)
    env.pop("GITHUB_TOKEN", None)
    return env


def _run_bot(home: Path, args):
    return subprocess.run(
        [sys.executable, str(ROOT / "bot.py"), *args],
        cwd=ROOT, env=_env(home), text=True, capture_output=True,
    )


def _valid_bars(now: dt.datetime):
    ms = int(now.timestamp() * 1000)
    end = (ms // DAY) * DAY - DAY
    px = 7_000_000.0
    n = 130
    bars = []
    for i in range(n):
        ts = end - (n - 1 - i) * DAY
        bars.append({"ts": ts, "o": px, "h": px * 1.01, "l": px * 0.99, "c": px, "v": 1.0})
    return bars


def test_priority_and_thresholds():
    os.environ["BTC_TREND_HOME"] = tempfile.mkdtemp(prefix="halt-unit-")
    from halt import (
        S1_DD, S2_DD, S5_FLOOR_JPY, choose_condition, drawdown_conditions,
        s4_reason, s5_reason,
    )
    assert S1_DD == -0.35
    assert S2_DD == -0.626
    assert S5_FLOOR_JPY == 10_000
    assert choose_condition(["S1", "S3", "S5"]) == "S5"
    assert choose_condition(["S2", "S3"]) == "S2"
    assert choose_condition(["S4", "S1"]) == "S4"
    assert choose_condition(["S3", "S4"]) == "S3"
    ids = [c for c, _ in drawdown_conditions(-0.70)]
    assert ids == ["S2", "S1"]
    assert drawdown_conditions(-0.35)[0][0] == "S1"
    # -62.6% ちょうどは「超える」に入らない。-35% には達している。
    assert [c for c, _ in drawdown_conditions(-0.626)] == ["S1"]
    assert [c for c, _ in drawdown_conditions(-0.627)][0] == "S2"
    assert drawdown_conditions(-0.10) == []
    assert s5_reason(10_000, True) is not None
    assert s5_reason(10_000, False) is None
    assert s5_reason(1_000_000, False) is None
    flat = [(1_000_000, 1_000_000)] * 400
    assert s4_reason(flat) is None
    lose = []
    for i in range(365):
        # 戦略だけ毎日少し減る。買い持ちは横ばい。DD も戦略の方が深い。
        lose.append((1_000_000 * (0.999 ** i), 1_000_000))
    assert s4_reason(lose) is not None
    print("test_priority_and_thresholds ok")


def test_consecutive_failures_and_blocked_trade():
    home = Path(tempfile.mkdtemp(prefix="halt-bot-"))
    (home / "state").mkdir(parents=True)
    (home / "bars.json").write_text("[]")
    first = _run_bot(home, ["--dry-run", "--data-file", str(home / "bars.json"), "--now", "2026-04-01T01:00:00+00:00"])
    second = _run_bot(home, ["--dry-run", "--data-file", str(home / "bars.json"), "--now", "2026-04-02T01:00:00+00:00"])
    assert first.returncode == 2, first.stderr + first.stdout
    assert second.returncode == 2, second.stderr + second.stdout
    same = _run_bot(home, ["--dry-run", "--data-file", str(home / "bars.json"), "--now", "2026-04-02T08:00:00+00:00"])
    assert same.returncode == 2
    streak = json.loads((home / "state" / "failure_streak.json").read_text())
    assert streak["count"] == 2, streak
    assert streak["last_day"] == "2026-04-02"
    halt = json.loads((home / "state" / "halt.json").read_text())
    assert halt["condition"] == "S3", halt
    assert "2日連続" in halt["reason"]
    assert halt["triggered_at"]

    now = dt.datetime(2026, 4, 3, 1, 0, tzinfo=dt.timezone.utc)
    (home / "valid.json").write_text(json.dumps(_valid_bars(now)))
    (home / "state" / "paper_state.json").write_text(json.dumps({
        "initial_jpy": 1_000_000, "cash_jpy": 0.0, "btc": 0.01,
        "last_bar": None, "trades": [], "created": "2026-04-01 00:00:00 JST",
    }))
    blocked = _run_bot(home, ["--dry-run", "--data-file", str(home / "valid.json"), "--now", "2026-04-03T01:00:00+00:00"])
    assert blocked.returncode == 0, blocked.stderr + blocked.stdout
    assert "HALT(S3)" in blocked.stdout
    after = json.loads((home / "state" / "paper_state.json").read_text())
    assert after["btc"] == 0.01, after
    assert after["cash_jpy"] == 0.0
    assert json.loads((home / "state" / "halt.json").read_text())["condition"] == "S3"

    # 同じ足・同じ状態で停止が無ければ売る。比較は別ディレクトリ。
    other = Path(tempfile.mkdtemp(prefix="halt-trade-"))
    (other / "state").mkdir(parents=True)
    (other / "valid.json").write_text((home / "valid.json").read_text())
    (other / "state" / "paper_state.json").write_text((home / "state" / "paper_state.json").read_text())
    # 上の blocked が last_bar を書いたので、比較用は last_bar なしの初期状態に戻す。
    (other / "state" / "paper_state.json").write_text(json.dumps({
        "initial_jpy": 1_000_000, "cash_jpy": 0.0, "btc": 0.01,
        "last_bar": None, "trades": [], "created": "2026-04-01 00:00:00 JST",
    }))
    traded = _run_bot(other, ["--dry-run", "--data-file", str(other / "valid.json"), "--now", "2026-04-03T01:00:00+00:00"])
    assert traded.returncode == 0, traded.stderr + traded.stdout
    sold = json.loads((other / "state" / "paper_state.json").read_text())
    assert sold["btc"] == 0.0, sold
    assert not (other / "state" / "halt.json").exists()
    print("test_consecutive_failures_and_blocked_trade ok")


def test_mismatch_sets_halt_and_blocks():
    home = Path(tempfile.mkdtemp(prefix="halt-mismatch-"))
    os.environ["BTC_TREND_HOME"] = str(home)
    from halt import load_halt, mismatch_reason, set_halt
    close = [7_000_000.0] * 150
    high = [7_070_000.0] * 150
    low = [6_930_000.0] * 150
    assert mismatch_reason(0.0, {20: 0, 55: 0, 100: 0}, close, high, low) is None
    reason = mismatch_reason(1.0, {20: 1, 55: 1, 100: 1}, close, high, low)
    assert reason and "不一致" in reason
    set_halt("S3", reason)
    assert load_halt()["condition"] == "S3"

    now = dt.datetime(2026, 4, 3, 1, 0, tzinfo=dt.timezone.utc)
    (home / "valid.json").write_text(json.dumps(_valid_bars(now)))
    (home / "state").mkdir(parents=True, exist_ok=True)
    (home / "state" / "paper_state.json").write_text(json.dumps({
        "initial_jpy": 1_000_000, "cash_jpy": 0.0, "btc": 0.01,
        "last_bar": None, "trades": [], "created": "2026-04-01 00:00:00 JST",
    }))
    blocked = _run_bot(home, ["--dry-run", "--data-file", str(home / "valid.json"), "--now", "2026-04-03T01:00:00+00:00"])
    assert blocked.returncode == 0, blocked.stderr + blocked.stdout
    assert "HALT(S3)" in blocked.stdout
    after = json.loads((home / "state" / "paper_state.json").read_text())
    assert after["btc"] == 0.01
    print("test_mismatch_sets_halt_and_blocks ok")


def test_live_still_blocked():
    home = Path(tempfile.mkdtemp(prefix="halt-live-"))
    proc = _run_bot(home, ["--live"])
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert not (home / "state" / "halt.json").exists()
    print("test_live_still_blocked ok")


def test_real_state_untouched():
    real = ROOT / "state" / "halt.json"
    assert not real.exists()
    print("test_real_state_untouched ok")


if __name__ == "__main__":
    test_priority_and_thresholds()
    test_consecutive_failures_and_blocked_trade()
    test_mismatch_sets_halt_and_blocks()
    test_live_still_blocked()
    test_real_state_untouched()
    print("ALL_HALT_TESTS_OK")
