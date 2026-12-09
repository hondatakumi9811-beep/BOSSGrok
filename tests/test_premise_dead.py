#!/usr/bin/env python3
"""前提死-P1/P2/P3。一時ディレクトリだけ。state/ と logs/ は触らない。"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from premise_dead import (  # noqa: E402
    P1_TRAIL_POINTS,
    P1_WINDOW,
    P2_DD,
    P3_STREAK,
    evaluate_premise_dead,
)


def _flat(n, bump=0.0, at=-1):
    xs = [0.0] * n
    if bump:
        xs[at] = bump
    return xs


def _eval(s, b, equity, peak, trips):
    return evaluate_premise_dead(s, b, equity, peak, trips)


def test_p1_fires():
    s = _flat(P1_WINDOW, bump=-0.20, at=0)
    b = _flat(P1_WINDOW, bump=0.70, at=-1)
    got = _eval(s, b, 1.0, 1.0, [])
    assert got["p1"] == "fire", got
    assert "P1" in got["fired"]
    assert got["trail_pp"] > P1_TRAIL_POINTS
    assert got["compression"] < 0


def test_p1_exactly_60_does_not_fire():
    s = _flat(P1_WINDOW, bump=-0.20, at=0)
    b = _flat(P1_WINDOW, bump=0.40, at=-1)  # 0.40 - (-0.20) = 60 points, compression still negative
    got = _eval(s, b, 1.0, 1.0, [])
    assert abs(got["trail_pp"] - 60.0) < 1e-6, got["trail_pp"]
    assert got["compression"] < 0
    assert got["p1"] == "ok", got
    assert "P1" not in got["fired"]


def test_p1_compression_zero_does_not_fire():
    s = _flat(P1_WINDOW, bump=-0.10, at=0)
    # 戦略も買い持ちも同じ -10% の谷。そのあと買い持ちだけ +80% 相当を足す。
    b = _flat(P1_WINDOW, bump=-0.10, at=0)
    b[-1] = 0.90
    got = _eval(s, b, 1.0, 1.0, [])
    assert got["trail_pp"] > P1_TRAIL_POINTS, got["trail_pp"]
    assert abs(got["compression"]) < 1e-9, got["compression"]
    assert got["p1"] == "ok", got


def test_p2_fires():
    got = _eval([], [], 1000 * (1.0 + P2_DD) - 1.0, 1000.0, [])
    assert got["p2"] == "fire", got
    assert "P2" in got["fired"]
    assert got["current_dd"] < P2_DD


def test_p2_exactly_does_not_fire():
    got = _eval([], [], 1000 * (1.0 + P2_DD), 1000.0, [])
    assert abs(got["current_dd"] - P2_DD) < 1e-9, got["current_dd"]
    assert got["p2"] == "ok", got
    assert "P2" not in got["fired"]


def test_p3_fires_at_7():
    trips = [-0.01] * P3_STREAK
    got = _eval([], [], 1.0, 1.0, trips)
    assert got["losing_streak"] == 7
    assert got["p3"] == "fire"
    assert "P3" in got["fired"]


def test_p3_exactly_6_does_not_fire():
    got = _eval([], [], 1.0, 1.0, [-0.01] * (P3_STREAK - 1))
    assert got["losing_streak"] == 6
    assert got["p3"] == "ok"
    assert "P3" not in got["fired"]


def test_none_fire():
    s = _flat(P1_WINDOW, bump=0.01, at=-1)
    b = _flat(P1_WINDOW, bump=0.01, at=-1)
    got = _eval(s, b, 100.0, 100.0, [0.02, -0.01, 0.03])
    assert got["fired"] == [], got
    assert got["p1"] == "ok"
    assert got["p2"] == "ok"
    assert got["p3"] == "ok"


def test_insufficient_data():
    got = _eval(_flat(P1_WINDOW - 1), _flat(P1_WINDOW - 1), 100.0, 100.0, [])
    assert got["p1"] == "insufficient_data", got
    assert got["trail_pp"] is None
    assert "P1" not in got["fired"]
    assert got["p2"] == "ok"


def test_enforce_paper_and_live_and_noop(tmp):
    os.environ.pop("GITHUB_ACTIONS", None)
    os.environ["BTC_TREND_NO_ISSUE"] = "1"
    os.environ.pop("ALERT_WEBHOOK_URL", None)
    from weekly_report import enforce_premise_dead

    quiet = {
        "fired": [],
        "p1": "ok",
        "p2": "ok",
        "p3": "ok",
    }
    root = Path(tmp) / "noop"
    (root / "state").mkdir(parents=True)
    before = {"cash_jpy": 100.0, "btc": 0.01, "trades": []}
    (root / "state" / "paper_state.json").write_text(json.dumps(before))
    assert enforce_premise_dead(root, quiet, "2026-12-01", bid=1_000_000) is None
    assert json.loads((root / "state" / "paper_state.json").read_text())["btc"] == 0.01
    assert not (root / "state" / "halt.json").exists()

    paper = Path(tmp) / "paper"
    (paper / "state").mkdir(parents=True)
    (paper / "state" / "paper_state.json").write_text(json.dumps({"cash_jpy": 0.0, "btc": 0.01, "trades": []}))
    fired = {"fired": ["P2"], "p1": "insufficient_data", "p2": "fire", "p3": "ok"}
    halt = enforce_premise_dead(paper, fired, "2026-12-01", bid=1_000_000)
    assert halt["condition"] == "PREMISE_DEAD_P2"
    st = json.loads((paper / "state" / "paper_state.json").read_text())
    assert st["btc"] == 0.0
    px = 1_000_000 * 0.999
    proceeds = 0.01 * px * 0.999
    assert abs(st["cash_jpy"] - proceeds) < 1e-6
    assert st["trades"][-1]["reason"] == "HALT_LIQUIDATE_PREMISE_DEAD_P2"
    log = (paper / "logs" / "decisions.jsonl").read_text()
    assert "HALT_LIQUIDATE_PREMISE_DEAD_P2" in log

    live = Path(tmp) / "live"
    (live / "state").mkdir(parents=True)
    (live / "state" / "paper_state.json").write_text(json.dumps({"cash_jpy": 50.0, "btc": 0.02, "trades": []}))
    halt = enforce_premise_dead(live, fired, "2026-12-01", bid=1_000_000, is_live=True)
    assert halt["liquidation_failed"] is True
    st = json.loads((live / "state" / "paper_state.json").read_text())
    assert st["btc"] == 0.02
    assert st["cash_jpy"] == 50.0
    assert "売買せず" in (live / "logs" / "decisions.jsonl").read_text()

    held = Path(tmp) / "held"
    os.environ["BTC_TREND_HOME"] = str(held)
    (held / "state").mkdir(parents=True)
    from halt import set_halt
    set_halt("S2", "already")
    (held / "state" / "paper_state.json").write_text(json.dumps({"cash_jpy": 1.0, "btc": 0.5, "trades": []}))
    assert enforce_premise_dead(held, fired, "2026-12-01", bid=1_000_000) is None
    st = json.loads((held / "state" / "paper_state.json").read_text())
    assert st["btc"] == 0.5
    assert json.loads((held / "state" / "halt.json").read_text())["condition"] == "S2"


def main():
    test_p1_fires()
    test_p1_exactly_60_does_not_fire()
    test_p1_compression_zero_does_not_fire()
    test_p2_fires()
    test_p2_exactly_does_not_fire()
    test_p3_fires_at_7()
    test_p3_exactly_6_does_not_fire()
    test_none_fire()
    test_insufficient_data()
    test_enforce_paper_and_live_and_noop(tempfile.mkdtemp(prefix="premise-"))
    print("test_premise_dead ok")


if __name__ == "__main__":
    main()
