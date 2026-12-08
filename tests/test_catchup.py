#!/usr/bin/env python3
"""取りこぼしのキャッチアップ。実 state は使わない。"""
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
NOW = dt.datetime(2026, 8, 10, 12, 0, tzinfo=dt.timezone.utc)  # 最新確定足は 2026-08-09


def _env(home: Path):
    env = os.environ.copy()
    env["BTC_TREND_HOME"] = str(home)
    env["BTC_TREND_NO_ISSUE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("GITHUB_ACTIONS", None)
    env.pop("GITHUB_TOKEN", None)
    return env


def _bars():
    ms = int(NOW.timestamp() * 1000)
    end = (ms // DAY) * DAY - DAY  # 2026-08-09 00:00 UTC
    px = 7_000_000.0
    out = []
    for i in range(140):
        ts = end - (139 - i) * DAY
        # 翌足の始値を足ごとに変えて、バックフィル約定が識別できるようにする。
        op = px + i
        out.append({"ts": ts, "o": op, "h": op * 1.01, "l": op * 0.99, "c": op, "v": 1.0})
    return out


def _run(home: Path):
    data = home / "bars.json"
    data.write_text(json.dumps(_bars()))
    return subprocess.run(
        [sys.executable, str(ROOT / "bot.py"), "--dry-run", "--data-file", str(data),
         "--now", NOW.isoformat()],
        cwd=ROOT, env=_env(home), text=True, capture_output=True,
    )


def _init(home: Path, last_bar, btc=0.0, cash=1_000_000.0):
    (home / "state").mkdir(parents=True)
    (home / "logs").mkdir(parents=True)
    (home / "state" / "paper_state.json").write_text(json.dumps({
        "initial_jpy": 1_000_000, "cash_jpy": cash, "btc": btc,
        "last_bar": last_bar, "trades": [], "created": "2026-08-01 00:00:00 JST",
        "benchmark": {"start_bar": "2026-08-01", "start_close": 7_000_000.0, "initial_jpy": 1_000_000.0},
    }))


def _rows(home: Path):
    path = home / "logs" / "decisions.jsonl"
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]


def _state(home: Path):
    return json.loads((home / "state" / "paper_state.json").read_text())


def test_gap0_is_noop():
    home = Path(tempfile.mkdtemp(prefix="cu-0-"))
    _init(home, "2026-08-09", btc=0.01, cash=0.0)
    proc = _run(home)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert _rows(home) == []
    assert _state(home)["btc"] == 0.01
    again = _run(home)
    assert again.returncode == 0
    assert _rows(home) == []
    assert _state(home)["btc"] == 0.01
    print("test_gap0_is_noop ok")


def test_gap1_latest_only_not_backfilled():
    home = Path(tempfile.mkdtemp(prefix="cu-1-"))
    _init(home, "2026-08-08")
    proc = _run(home)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    rows = _rows(home)
    assert [r["bar_utc"] for r in rows] == ["2026-08-09"]
    assert rows[0]["backfilled"] is False
    assert rows[0]["run_delay_min"] == round((12 * 60) - 10, 1)  # 12:00 − 00:10
    assert rows[0]["price_src"] == "ticker"
    assert "bh_equity_jpy" in rows[0]
    assert _state(home)["last_bar"] == "2026-08-09"
    before = len(rows)
    assert _run(home).returncode == 0
    assert len(_rows(home)) == before
    print("test_gap1_latest_only_not_backfilled ok")


def test_gap2_backfilled_trade_then_idempotent():
    home = Path(tempfile.mkdtemp(prefix="cu-2-"))
    _init(home, "2026-08-07", btc=0.01, cash=0.0)
    bars = _bars()
    by_day = {}
    for b in bars:
        day = dt.datetime.fromtimestamp(b["ts"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
        by_day[day] = b
    proc = _run(home)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    rows = _rows(home)
    assert [r["bar_utc"] for r in rows] == ["2026-08-08", "2026-08-09"], [r["bar_utc"] for r in rows]
    older, latest = rows
    assert older["backfilled"] is True
    assert latest["backfilled"] is False
    assert older["order"]["side"] == "SELL"
    recon = round(by_day["2026-08-09"]["o"] * (1 - 0.001))
    assert older["order"]["price"] == recon
    assert "ticker_fill_jpy" in older["order"]
    assert older["order"]["fill_diff_jpy"] == older["order"]["ticker_fill_jpy"] - older["order"]["price"]
    assert older["run_delay_min"] > latest["run_delay_min"]
    assert _state(home)["btc"] == 0.0
    assert _state(home)["last_bar"] == "2026-08-09"
    # 同じ足は二度目に売らない。
    assert _run(home).returncode == 0
    assert len(_rows(home)) == 2
    assert _state(home)["btc"] == 0.0
    print("test_gap2_backfilled_trade_then_idempotent ok")


def test_logged_bar_is_not_rejudged():
    home = Path(tempfile.mkdtemp(prefix="cu-log-"))
    _init(home, "2026-08-07", btc=0.01, cash=0.0)
    (home / "logs" / "decisions.jsonl").write_text(json.dumps({
        "bar_utc": "2026-08-08", "action": "HOLD", "close": 1, "target_weight": 0,
    }) + "\n")
    proc = _run(home)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    rows = _rows(home)
    assert [r["bar_utc"] for r in rows] == ["2026-08-08", "2026-08-09"]
    assert rows[1]["backfilled"] is False
    # 08-08 はログにあるので売っていない。08-09 が最新なのでここで売る。
    assert rows[1]["order"]["side"] == "SELL"
    assert _state(home)["btc"] == 0.0
    print("test_logged_bar_is_not_rejudged ok")


def test_real_logs_untouched():
    assert not (ROOT / "state" / "halt.json").exists()
    print("test_real_logs_untouched ok")


if __name__ == "__main__":
    test_gap0_is_noop()
    test_gap1_latest_only_not_backfilled()
    test_gap2_backfilled_trade_then_idempotent()
    test_logged_bar_is_not_rejudged()
    test_real_logs_untouched()
    print("ALL_CATCHUP_TESTS_OK")
