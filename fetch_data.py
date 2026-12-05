#!/usr/bin/env python3
"""bitbank公開APIから BTC/JPY 日足を年ごとに取得して data/btc_jpy_1day.csv に保存する。
bitbankの日足は UTC 0:00 区切り（= JST 9:00 区切り）。タイムスタンプは足の開始時刻(ms, UTC)。"""
import csv, json, sys, time, datetime as dt
import urllib.request
from pathlib import Path

BASE = "https://public.bitbank.cc/btc_jpy/candlestick/1day/{}"
OUT = Path(__file__).parent / "data" / "btc_jpy_1day.csv"

def fetch_year(y):
    req = urllib.request.Request(BASE.format(y), headers={"User-Agent": "btc-trend/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        j = json.load(r)
    if j.get("success") != 1:
        raise RuntimeError(f"API error {y}: {j}")
    return j["data"]["candlestick"][0]["ohlcv"]

def main():
    rows = {}
    this_year = dt.datetime.now(dt.timezone.utc).year
    for y in range(2014, this_year + 1):
        try:
            data = fetch_year(y)
        except Exception as e:
            print(y, "ERR", e); continue
        print(y, len(data))
        for o, h, l, c, v, ts in data:
            rows[int(ts)] = (float(o), float(h), float(l), float(c), float(v))
        time.sleep(0.3)
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date_utc", "open", "high", "low", "close", "volume"])
        for ts in sorted(rows):
            d = dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
            w.writerow([d, *rows[ts]])
    print("saved", OUT, len(rows))

if __name__ == "__main__":
    main()
