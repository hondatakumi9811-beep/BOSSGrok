#!/usr/bin/env python3
"""鮮度チェックを必ず STALE にする日足 JSON を書く。実価格でも実 state でもない。"""
import json, sys, datetime as dt
from pathlib import Path

DAY_MS = 86_400_000


def bars(now: dt.datetime | None = None):
    now = now or dt.datetime.now(dt.timezone.utc)
    end_day = (int(now.timestamp() * 1000) // DAY_MS) * DAY_MS - 10 * DAY_MS
    n = 120
    px = 7_000_000.0
    out = []
    for i in range(n):
        ts = end_day - (n - 1 - i) * DAY_MS
        out.append({"ts": ts, "o": px, "h": px * 1.01, "l": px * 0.99, "c": px, "v": 1.0})
    return out


def main():
    dest = Path(sys.argv[1])
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(bars()))
    print("wrote", dest, "bars", 120)


if __name__ == "__main__":
    main()
