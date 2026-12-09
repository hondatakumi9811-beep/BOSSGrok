#!/usr/bin/env python3
"""BTC/JPY 日足トレンドフォロー bot（フェーズ1: ドライラン/ペーパートレード）。
cronで1日1回。AI不使用・ルールベースのみ。標準ライブラリのみで動く。

使い方:
  python3 bot.py                 # ドライラン（デフォルト）。ペーパー口座を更新
  python3 bot.py --dry-run --check   # 状態を変えずシグナルだけ表示
  python3 bot.py --live          # ライブ。フェーズ1では実装を意図的にブロックしている（下記参照）

終了コード: 0=正常 1=エラー 2=データ異常(古い/欠損) 3=ライブ拒否
"""
import argparse, json, math, os, sys, time, datetime as dt, urllib.request
from pathlib import Path

from strategy import composite, target_from_avg, DEFAULT_LOOKBACKS
from notify import alert, ping_healthcheck
from halt import LIQUIDATING_CONDITIONS, assess_stops, load_halt, note_failure, note_success, set_halt

HOME = Path(os.environ.get("BTC_TREND_HOME", Path(__file__).parent))
STATE = HOME / "state" / "paper_state.json"
LAST_OK = HOME / "state" / "last_ok.json"
LOGDIR = HOME / "logs"
PAIR = "btc_jpy"
FEE = 0.0010          # テイカー（成行）。bitbank BTC/JPY現物: メイカー0% / テイカー0.10%
SLIP = 0.0010         # スリッページ想定（バックテストと同じ）
MIN_LOT = 0.0001      # bitbank BTC/JPY 最小注文数量
BAND = 0.05           # 目標比率との差がこれ未満ならリバランスしない
DAY_MS = 86_400_000
NEED_BARS = max(DEFAULT_LOOKBACKS) + 5


class DataError(Exception):
    pass


def http_json(url, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "btc-trend/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.load(r)
            if j.get("success") != 1:
                raise DataError(f"API success!=1: {str(j)[:200]}")
            return j["data"]
        except Exception as e:  # noqa
            last = e
            time.sleep(2 * (i + 1))
    raise DataError(f"取得失敗 {url}: {last}")


def fetch_bars(now_utc: dt.datetime):
    """直近2年分の日足。bitbankの日足は UTC0:00区切り(JST9:00)。ts=足の開始時刻(ms)。"""
    bars = {}
    for y in (now_utc.year - 1, now_utc.year):
        data = http_json(f"https://public.bitbank.cc/{PAIR}/candlestick/1day/{y}")
        for o, h, l, c, v, ts in data["candlestick"][0]["ohlcv"]:
            bars[int(ts)] = dict(ts=int(ts), o=float(o), h=float(h), l=float(l), c=float(c), v=float(v))
    return [bars[k] for k in sorted(bars)]


def validate(bars, now_utc: dt.datetime):
    """未確定足を除外し、鮮度・欠損・異常値を検査。完成した足のリストを返す。"""
    now_ms = int(now_utc.timestamp() * 1000)
    done = [b for b in bars if b["ts"] + DAY_MS <= now_ms]
    if len(done) < NEED_BARS:
        raise DataError(f"足が足りない: {len(done)}本 < {NEED_BARS}")
    expected_start = (now_ms // DAY_MS) * DAY_MS - DAY_MS      # 直近に確定したはずの足の開始時刻
    latest = done[-1]
    if latest["ts"] != expected_start:
        got = dt.datetime.fromtimestamp(latest["ts"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
        exp = dt.datetime.fromtimestamp(expected_start / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
        raise DataError(f"STALE: 最新の確定足={got}(UTC日付) だが期待は{exp}")
    recent = done[-NEED_BARS:]
    for a, b in zip(recent, recent[1:]):
        if b["ts"] - a["ts"] != DAY_MS:
            raise DataError("GAP: 直近データに欠損日あり")
    for b in recent:
        if not (b["l"] <= min(b["o"], b["c"]) and b["h"] >= max(b["o"], b["c"]) and b["l"] > 0):
            raise DataError(f"異常な足: {b}")
    for a, b in zip(recent, recent[1:]):
        if abs(b["c"] / a["c"] - 1) > 0.5:
            raise DataError(f"前日比±50%超の異常値: {b}")
    return done


def bar_date(b):
    return dt.datetime.fromtimestamp(b["ts"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def run_delay_min(now_utc: dt.datetime, bar) -> float:
    """実行時刻から「足の確定 + 10分」までの遅れ（分）。

    足の確定は開始時刻の24時間後（翌 00:00 UTC）。予定判定はその10分後。
    正の値は予定より遅い。テストでは --now を実行時刻にする。
    """
    close_at = dt.datetime.fromtimestamp((bar["ts"] + DAY_MS) / 1000, dt.timezone.utc)
    due = close_at + dt.timedelta(minutes=10)
    return round((now_utc - due).total_seconds() / 60.0, 1)


def logged_bar_dates():
    """decisions.jsonl に一度でも出た足。再判定しない。"""
    found = set()
    path = LOGDIR / "decisions.jsonl"
    if not path.exists():
        return found
    for ln in path.read_text().splitlines():
        if not ln.strip():
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if rec.get("bar_utc"):
            found.add(rec["bar_utc"])
    return found


def bars_to_judge(done, last_bar, logged):
    """last_bar より後で、ログに無い確定足を古い順。初回（last_bar 無し）は最新の1本だけ。"""
    if not last_bar:
        return [done[-1]]
    pending = []
    for bar in done:
        day = bar_date(bar)
        if day <= last_bar or day in logged:
            continue
        pending.append(bar)
    return pending


def load_state(capital):
    if STATE.exists():
        return json.loads(STATE.read_text())
    return dict(initial_jpy=capital, cash_jpy=float(capital), btc=0.0, last_bar=None, trades=[], created=now_jst_str())


def _first_logged_bar():
    path = LOGDIR / "decisions.jsonl"
    if not path.exists():
        return None
    for ln in path.read_text().splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("bar_utc") and r.get("close"):
            return dict(start_bar=r["bar_utc"], start_close=float(r["close"]))
    return None


def benchmark(st, bar, close):
    """買い持ちベンチマーク（並走記録）。基準は最初の判定足の終値で、初期資金と同額からスタート。
    基準は state に保存し、以降は変えない。評価額 = 初期資金 × その足の終値 / 基準終値（売買コストなし）。"""
    bm = st.get("benchmark")
    if not bm:
        # 既存の運用に後から足す場合は、ログの最初の判定足を基準にする
        bm = _first_logged_bar() or dict(start_bar=bar, start_close=float(close))
        bm = dict(start_bar=bm["start_bar"], start_close=float(bm["start_close"]),
                  initial_jpy=float(st["initial_jpy"]))
        st["benchmark"] = bm
    return bm, round(bm["initial_jpy"] * float(close) / bm["start_close"])


def save_state(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False)); tmp.replace(STATE)


def now_jst_str():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S JST")


def log_decision(rec):
    LOGDIR.mkdir(parents=True, exist_ok=True)
    with open(LOGDIR / "decisions.jsonl", "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def equity_history(today_bar, equity, bh):
    """SKIP を除いた日次評価。S4 は 365 点未満では不成立。"""
    pts = []
    seen = set()
    path = LOGDIR / "decisions.jsonl"
    if path.exists():
        for ln in path.read_text().splitlines():
            if not ln.strip():
                continue
            r = json.loads(ln)
            bar = r.get("bar_utc")
            if not bar or bar in seen or str(r.get("action", "")).startswith("SKIP"):
                continue
            if r.get("equity_jpy") is None:
                continue
            seen.add(bar)
            pts.append((bar, float(r["equity_jpy"]), float(r.get("bh_equity_jpy") or r["equity_jpy"])))
    if today_bar not in seen:
        pts.append((today_bar, float(equity), float(bh)))
    pts.sort()
    return [(e, b) for _, e, b in pts]


def submit_live_market_sell(order) -> bool:
    """実弾の成行売り。フェーズ1では未実装なので失敗を返す。リトライしない。

    --live は run() の入口で終了コード 3 になり、通常はここまで来ない。
    フェーズ2で発注を足すときも、この関数が売りを出してから halt.json を書く。
    """
    del order
    return False


def liquidate_for_halt(st, bid, condition: str, is_live: bool):
    """全量を現金にする。ペーパーは通常の手仕舞いと同じ bid×(1-0.001)、手数料 0.10%。

    戻り値は (order or None, failed)。現金なら order は None。失敗しても繰り返さない。
    S3 からは呼ばない。
    """
    if condition not in LIQUIDATING_CONDITIONS and not str(condition).startswith("PREMISE_DEAD_"):
        raise ValueError(condition)
    if st["btc"] < MIN_LOT - 1e-12:
        return None, False
    qty = st["btc"]
    px = bid * (1 - SLIP)
    proceeds = qty * px * (1 - FEE)
    order = dict(side="SELL", qty=round(qty, 8), price=round(px), fee_jpy=round(qty * px * FEE),
                 jpy=round(proceeds), reason=f"HALT_LIQUIDATE_{condition}", halt_condition=condition)
    if is_live:
        if not submit_live_market_sell(order):
            return order, True
    st["cash_jpy"] += proceeds
    st["btc"] = 0.0
    return order, False


def market_prices(fallback_close):
    """成行想定の価格。ticker(最良売/買気配)を使い、取れなければ直近終値で代用(警告)。"""
    try:
        t = http_json(f"https://public.bitbank.cc/{PAIR}/ticker", retries=2)
        return float(t["sell"]), float(t["buy"]), "ticker"       # (買う時の価格=ask, 売る時=bid)
    except Exception as e:  # noqa
        alert("WARN", "ticker取得失敗: 終値で代用", str(e))
        return fallback_close, fallback_close, "close_fallback"


# ---------------------------------------------------------------- ライブ（フェーズ1ではブロック）
def live_guard():
    """ライブ実行の前提条件。フェーズ1では満たしても実装が無いので必ず拒否する。
    フェーズ2で bitbank private API(発注: POST /v1/user/spot/order, type=market, 要HMAC署名)を実装する際、
    ここに「--live フラグ + BITBANK_API_KEY/SECRET + BITBANK_LIVE_CONFIRM=YES_REAL_MONEY」を要求する。"""
    problems = []
    if not os.environ.get("BITBANK_API_KEY") or not os.environ.get("BITBANK_API_SECRET"):
        problems.append("BITBANK_API_KEY / BITBANK_API_SECRET が未設定")
    if os.environ.get("BITBANK_LIVE_CONFIRM") != "YES_REAL_MONEY":
        problems.append("BITBANK_LIVE_CONFIRM=YES_REAL_MONEY が未設定")
    problems.append("ライブ発注はフェーズ1では未実装（たくみくんの明示GO後にフェーズ2で実装）")
    return problems


def run(args):
    now_utc = dt.datetime.fromisoformat(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.timezone.utc)
    started = dt.datetime.now(dt.timezone.utc)

    if args.live:
        probs = live_guard()
        alert("ERROR", "ライブ実行を拒否", " / ".join(probs))
        return 3

    bars = fetch_bars(now_utc) if not args.data_file else json.loads(Path(args.data_file).read_text())
    done = validate(bars, now_utc)
    latest = done[-1]
    close = [b["c"] for b in done]; high = [b["h"] for b in done]; low = [b["l"] for b in done]
    avg, subs = composite(close, high, low, DEFAULT_LOOKBACKS)
    by_ts = {b["ts"]: i for i, b in enumerate(done)}

    st = load_state(args.capital)
    logged = logged_bar_dates()
    pending = bars_to_judge(done, st.get("last_bar"), logged)
    if not pending:
        # 判定済み。ログも state も触らない（追加の cron が空コミットになる）。
        return 0

    ask_now, bid_now, price_src_now = market_prices(latest["c"])
    saw_fresh_s3 = False
    for bar in pending:
        idx = by_ts[bar["ts"]]
        day = bar_date(bar)
        target = target_from_avg(avg[idx], args.signal)
        sub_now = {n: s[idx] for n, s in zip(DEFAULT_LOOKBACKS, subs)}
        backfilled = bar is not latest
        if backfilled:
            nxt = done[idx + 1]
            ask = bid = float(nxt["o"])
            price_src = "next_open"
        else:
            ask, bid, price_src = ask_now, bid_now, price_src_now
        equity = st["cash_jpy"] + st["btc"] * bid
        weight = (st["btc"] * bid / equity) if equity > 0 else 0.0
        bm, bh_equity = benchmark(st, day, bar["c"])
        rec = dict(run_jst=now_jst_str(), mode="dry-run", bar_utc=day, close=bar["c"], sub_signals=sub_now,
                   avg=avg[idx], signal_mode=args.signal, target_weight=target, current_weight=round(weight, 4),
                   equity_jpy=round(equity), price_src=price_src,
                   bh_equity_jpy=bh_equity, bh_start_bar=bm["start_bar"],
                   backfilled=backfilled, run_delay_min=run_delay_min(now_utc, bar))

        halt = load_halt()
        fresh_halt = None
        if not halt and not args.check:
            peak = max(float(st.get("peak_equity_jpy") or 0.0), float(equity))
            st["peak_equity_jpy"] = peak
            fresh_halt = assess_stops(
                equity=equity, peak=peak, paper_target=target, paper_subs=sub_now,
                close=close[: idx + 1], high=high[: idx + 1], low=low[: idx + 1],
                mode=args.signal, is_live=False,
                history=equity_history(day, equity, bh_equity),
            )
        if fresh_halt:
            cid, why = fresh_halt
            order = None
            failed = False
            # S5>S2>S3>S4>S1。S3 が勝ったときは売らない（価格が信用できない）。
            # それ以外が勝ったときは、シグナルがロングでも先に全量を売る。
            if cid in LIQUIDATING_CONDITIONS:
                order, failed = liquidate_for_halt(st, bid, cid, is_live=False)
                if failed:
                    alert("ERROR", f"停止の手仕舞い失敗 {cid}", why, kind="halt", bar=day)
            if cid == "S3":
                saw_fresh_s3 = True
            halt = set_halt(cid, why, liquidation_failed=failed)
            if order and not failed:
                rec["action"] = f"HALT_LIQUIDATE_{cid}"
                rec["order"] = order
                st["trades"].append(dict(rec_time=now_jst_str(), bar=day, **order))
            else:
                rec["action"] = f"HALT({cid}): 売買せず"
                rec["order"] = None
                if failed:
                    rec["liquidation_failed"] = True
            rec["halt"] = {k: halt[k] for k in ("condition", "reason", "triggered_at") if k in halt}
            if halt.get("liquidation_failed"):
                rec["halt"]["liquidation_failed"] = True
            rec["paper_after"] = dict(cash_jpy=round(st["cash_jpy"]), btc=st["btc"],
                                      equity_jpy=round(st["cash_jpy"] + st["btc"] * bid))
            print(json.dumps(rec, ensure_ascii=False, indent=2))
            st["last_bar"] = day
            log_decision(rec)
            save_state(st)
            alert("ERROR", f"停止中 {cid}", why, kind="halt", bar=day)
            continue
        if halt:
            # 既に止まっている回は売買しない（手仕舞いもしない）。
            rec["action"] = f"HALT({halt['condition']}): 売買せず"
            rec["order"] = None
            rec["halt"] = {k: halt[k] for k in ("condition", "reason", "triggered_at") if k in halt}
            print(json.dumps(rec, ensure_ascii=False, indent=2))
            if not args.check:
                st["last_bar"] = day
                log_decision(rec)
                save_state(st)
                alert("ERROR", f"停止中 {halt['condition']}", halt.get("reason", ""), kind="halt", bar=day)
            continue

        action = "HOLD"; order = None
        diff_w = target - weight
        if abs(diff_w) >= BAND:
            if diff_w > 0:   # 買い
                spend = min(st["cash_jpy"], diff_w * equity)
                qty = math.floor(spend / (ask * (1 + SLIP) * (1 + FEE)) / MIN_LOT) * MIN_LOT
                if qty >= MIN_LOT - 1e-12:
                    px = ask * (1 + SLIP); cost = qty * px * (1 + FEE)
                    order = dict(side="BUY", qty=round(qty, 4), price=round(px), fee_jpy=round(qty * px * FEE), jpy=round(cost))
                    if backfilled:
                        order["ticker_fill_jpy"] = round(ask_now * (1 + SLIP))
                        order["fill_diff_jpy"] = order["ticker_fill_jpy"] - order["price"]
                    if not args.check:
                        st["cash_jpy"] -= cost; st["btc"] += qty
                else:
                    action = "HOLD(最小ロット未満)"
            else:            # 売り
                qty = st["btc"] if target == 0 else math.floor(min(st["btc"], -diff_w * equity / bid) / MIN_LOT) * MIN_LOT
                if qty >= MIN_LOT - 1e-12:
                    px = bid * (1 - SLIP); proceeds = qty * px * (1 - FEE)
                    order = dict(side="SELL", qty=round(qty, 8), price=round(px), fee_jpy=round(qty * px * FEE), jpy=round(proceeds))
                    if backfilled:
                        order["ticker_fill_jpy"] = round(bid_now * (1 - SLIP))
                        order["fill_diff_jpy"] = order["ticker_fill_jpy"] - order["price"]
                    if not args.check:
                        st["cash_jpy"] += proceeds; st["btc"] -= qty
                        if st["btc"] < MIN_LOT: st["btc"] = 0.0
        if order:
            action = f"{order['side']} {order['qty']} BTC @ {order['price']:,} (手数料{order['fee_jpy']:,}円)"
        rec["action"] = action; rec["order"] = order
        rec["paper_after"] = dict(cash_jpy=round(st["cash_jpy"]), btc=st["btc"],
                                  equity_jpy=round(st["cash_jpy"] + st["btc"] * bid))
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        if args.check:
            continue
        if order:
            st["trades"].append(dict(rec_time=now_jst_str(), bar=day, **order))
            alert("INFO", f"[DRY-RUN] 売買シグナル {order['side']}", f"{action} / 判定足={day} 合成={avg[idx]:.2f} {sub_now}")
            if os.environ.get("NOTIFY_TRADES") == "1":
                alert("WARN", f"[DRY-RUN] {order['side']}", action, bar=day)
        st["last_bar"] = day
        save_state(st); log_decision(rec)

    if args.check:
        return 0
    mark_ok(started, st.get("last_bar") or bar_date(latest), st, bid_now)
    return 4 if saw_fresh_s3 else 0


def mark_ok(started, latest_date, st, px):
    LAST_OK.parent.mkdir(parents=True, exist_ok=True)
    LAST_OK.write_text(json.dumps(dict(finished_utc=dt.datetime.now(dt.timezone.utc).isoformat(), bar=latest_date,
                                       position="LONG" if st["btc"] > 0 else "CASH"), ensure_ascii=False))
    note_success()
    ping_healthcheck(True)


def failure_day(args):
    if getattr(args, "now", None):
        now = dt.datetime.fromisoformat(args.now)
        if now.tzinfo is None:
            now = now.replace(tzinfo=dt.timezone.utc)
        return now.date()
    return dt.datetime.now(dt.timezone.utc).date()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="(デフォルト) ペーパートレード")
    ap.add_argument("--live", action="store_true", help="ライブ(フェーズ1では拒否される)")
    ap.add_argument("--check", action="store_true", help="状態を更新せず判定だけ表示")
    ap.add_argument("--force", action="store_true", help="処理済みの足でも再処理")
    ap.add_argument("--signal", choices=["binary", "partial"], default="binary")
    ap.add_argument("--capital", type=float, default=float(os.environ.get("PAPER_CAPITAL", 1_000_000)), help="ペーパー初期資金(JPY)")
    ap.add_argument("--now", help="テスト用: 現在時刻を上書き(ISO, UTC)")
    ap.add_argument("--data-file", help="テスト用: ローソク足JSONを使用")
    args = ap.parse_args()
    LOGDIR.mkdir(parents=True, exist_ok=True)
    try:
        return run(args)
    except DataError as e:
        note_failure(failure_day(args))
        halt = load_halt()
        msg = str(e) if not halt else f"{e} / 停止 {halt['condition']}: {halt['reason']}"
        alert("ERROR", "データ異常（古い/欠損）: 売買せず終了", msg, kind="stale")
        ping_healthcheck(False)
        return 2
    except Exception as e:  # noqa
        import traceback
        note_failure(failure_day(args))
        halt = load_halt()
        detail = f"{type(e).__name__}: {e}\n{traceback.format_exc()[-800:]}"
        if halt:
            detail += f"\n停止 {halt['condition']}: {halt['reason']}"
        alert("ERROR", "bot実行失敗", detail, kind="failure")
        ping_healthcheck(False)
        return 1


if __name__ == "__main__":
    sys.exit(main())
