#!/usr/bin/env python3
"""03:00 UTC を過ぎても、当日 00:00 UTC に確定した足の判定が無ければ遅れ Issue を出す。

足の日付は昨日（UTC）。Watchdog の 30 時間閾値はここには無い。
--soft のときは Issue を出しても終了コード 0（watchdog の成否を変えない）。
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

from notify import alert

def _log_path() -> Path:
    home = Path(os.environ.get("BTC_TREND_HOME", Path(__file__).resolve().parent))
    return home / "logs" / "decisions.jsonl"


def due_bar(now_utc: dt.datetime):
    """03:00 UTC 以降なら、今日 00:00 UTC に確定した足（昨日の日付）を返す。前なら None。"""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.timezone.utc)
    deadline = now_utc.replace(hour=3, minute=0, second=0, microsecond=0)
    if now_utc < deadline:
        return None
    return (now_utc.date() - dt.timedelta(days=1)).isoformat()


def has_decision(bar: str, path: Path | None = None) -> bool:
    path = path or _log_path()
    if not path.exists():
        return False
    for ln in path.read_text().splitlines():
        if not ln.strip():
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if rec.get("bar_utc") == bar:
            return True
    return False


def delay_title(bar: str) -> str:
    return f"[遅延] 当日判定未着地 {bar}"


def open_delay_exists(bar: str) -> bool:
    """同じ足の遅れ Issue が open なら真。トークンが無ければ偽（まだ一度も出していない扱い）。"""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or "/" not in repo:
        return False
    from notify import _api, _gh
    qs = urlencode({"state": "open", "labels": "alert", "per_page": "100"})
    found = _gh("GET", f"{_api()}/repos/{repo}/issues?{qs}", token)
    needle = delay_title(bar)
    for item in found if isinstance(found, list) else []:
        if "pull_request" in item:
            continue
        if needle in (item.get("title") or ""):
            return True
    return False


def run(now: dt.datetime, soft: bool = False) -> int:
    bar = due_bar(now)
    if bar is None:
        print("03:00 UTC 前なので遅れ判定はしない")
        return 0
    if has_decision(bar):
        print(f"判定あり bar={bar}")
        return 0
    if open_delay_exists(bar):
        print(f"同じ足の遅れ Issue が open のため新規は出さない bar={bar}")
        return 0 if soft else 1
    alert(
        "ERROR",
        delay_title(bar),
        f"{bar} の確定足（当日 00:00 UTC 確定）の判定行が、03:00 UTC を過ぎても logs/decisions.jsonl に無い。"
        " 遅れの記録であり、キャッチアップを止める理由ではない。",
        kind="delay",
        bar=bar,
    )
    print(f"遅れ Issue を依頼 bar={bar}")
    return 0 if soft else 1


def main():
    return run(dt.datetime.now(dt.timezone.utc), soft="--soft" in sys.argv)


if __name__ == "__main__":
    sys.exit(main())
