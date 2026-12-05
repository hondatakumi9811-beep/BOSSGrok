#!/usr/bin/env python3
"""デッドマンスイッチ(ローカル版): state/last_ok.json の最終正常実行時刻が MAX_AGE_H 時間より古ければ警告。
botとは別のcronエントリで、bot実行の後の時間帯に動かす。（箱ごと止まった場合に備え、HEALTHCHECK_URL の外部監視も併用推奨）"""
import json, os, sys, datetime as dt
from pathlib import Path
from notify import alert

HOME = Path(os.environ.get("BTC_TREND_HOME", Path(__file__).parent))
MAX_AGE_H = float(os.environ.get("WATCHDOG_MAX_AGE_H", "30"))

def main():
    p = HOME / "state" / "last_ok.json"
    if not p.exists():
        alert("CRITICAL", "watchdog: 正常実行の記録がありません", str(p)); return 2
    j = json.loads(p.read_text())
    ts = dt.datetime.fromisoformat(j["finished_utc"])
    age = (dt.datetime.now(dt.timezone.utc) - ts).total_seconds() / 3600
    if age > MAX_AGE_H:
        alert("CRITICAL", "botが止まっています（デッドマンスイッチ）",
              f"最終正常実行から {age:.1f} 時間経過（閾値{MAX_AGE_H}h）。最終バー={j.get('bar')} 状態={j.get('position')}。"
              "BTCを保有したまま止まっている可能性があります。")
        return 2
    print(f"OK: 最終正常実行 {age:.1f}時間前 bar={j.get('bar')}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
