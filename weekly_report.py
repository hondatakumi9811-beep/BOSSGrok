#!/usr/bin/env python3
"""週次オペレーション報告。ルールベース。AI不使用。売買はしない。

最新の判定足が属する ISO 週を、その足まで書いて reports/weekly/YYYY-Www.md に保存する。
シグナル不一致（v1 の P2）があるときは終了コード 2。取得できなかっただけのときは 0。
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

from strategy import DEFAULT_LOOKBACKS, composite, target_from_avg

ROOT = Path(__file__).resolve().parent
EVAL_START = dt.date(2026, 12, 4)  # v1: 最初の判定足。基準書は変更しない。


def _load_jsonl(path: Path):
    if not path.exists():
        return []
    out = []
    for ln in path.read_text().splitlines():
        if ln.strip():
            out.append(json.loads(ln))
    return out


def _signal(weight) -> str:
    try:
        return "CASH" if float(weight) == 0.0 else "LONG"
    except (TypeError, ValueError):
        return "?"


def _yen(n) -> str:
    if n is None:
        return ""
    return f"{int(round(float(n))):,}"


def _parse_jst(text: str) -> dt.datetime:
    naive = dt.datetime.strptime(text.replace(" JST", ""), "%Y-%m-%d %H:%M:%S")
    return naive.replace(tzinfo=dt.timezone(dt.timedelta(hours=9))).astimezone(dt.timezone.utc)


def scheduled_at(bar: str) -> dt.datetime:
    """その足が確定した翌日 00:10 UTC。リトライの 00:40 ではなく、基準は 00:10。"""
    day = dt.date.fromisoformat(bar) + dt.timedelta(days=1)
    return dt.datetime(day.year, day.month, day.day, 0, 10, tzinfo=dt.timezone.utc)


def delay_minutes(run_utc: dt.datetime, bar: str) -> float:
    return (run_utc - scheduled_at(bar)).total_seconds() / 60.0


def median(values):
    ys = sorted(values)
    n = len(ys)
    if n == 0:
        return None
    if n % 2:
        return ys[n // 2]
    return (ys[n // 2 - 1] + ys[n // 2]) / 2.0


def _paper_run_starts():
    """日次ワークフローの開始時刻。トークンが無ければ gh、それも無ければ空。"""
    repo = os.environ.get("GITHUB_REPOSITORY", "hondatakumi9811-beep/BOSSGrok")
    path = f"/repos/{repo}/actions/workflows/paper-trade.yml/runs?per_page=100&status=completed"
    data = None
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        try:
            import urllib.request
            req = urllib.request.Request(
                "https://api.github.com" + path,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "btc-trend-weekly/1.0",
                },
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.load(r)
        except Exception:
            data = None
    if data is None:
        import subprocess
        proc = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
    starts = []
    for run in (data or {}).get("workflow_runs") or []:
        if run.get("event") not in (None, "schedule", "workflow_dispatch"):
            continue
        raw = run.get("run_started_at") or run.get("created_at")
        if not raw:
            continue
        starts.append(dt.datetime.fromisoformat(raw.replace("Z", "+00:00")))
    return starts


def _choose_start(rec, starts):
    logged = _parse_jst(rec["run_jst"])
    best = None
    best_gap = None
    for started in starts:
        gap = abs((started - logged).total_seconds())
        if best_gap is None or gap < best_gap:
            best, best_gap = started, gap
    if best is not None and best_gap is not None and best_gap <= 600:
        return best, "actions"
    return logged, "log"


def _public_closes(bars):
    """bot とは別の取得。公開ローソク足の終値だけ。"""
    import urllib.request
    years = sorted({int(b[:4]) for b in bars})
    out = {}
    for year in years:
        req = urllib.request.Request(
            f"https://public.bitbank.cc/btc_jpy/candlestick/1day/{year}",
            headers={"User-Agent": "btc-trend-weekly/1.0"},
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            payload = json.load(r)
        for _o, _h, _l, close, _v, ts in payload["data"]["candlestick"][0]["ohlcv"]:
            day = dt.datetime.fromtimestamp(int(ts) / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
            out[day] = float(close)
    return out


def _week_of(day: dt.date):
    iso = day.isocalendar()
    monday = day - dt.timedelta(days=iso.weekday - 1)
    sunday = monday + dt.timedelta(days=6)
    return iso.year, iso.week, monday, sunday


def _dates(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def _primary(records):
    """同じ足の SKIP 以外。無ければ最後の行。"""
    by = {}
    order = []
    for r in records:
        bar = r.get("bar_utc")
        if not bar:
            continue
        if bar not in by:
            order.append(bar)
            by[bar] = []
        by[bar].append(r)
    chosen = {}
    for bar in order:
        rows = by[bar]
        mains = [r for r in rows if not str(r.get("action", "")).startswith("SKIP")]
        chosen[bar] = mains[-1] if mains else rows[-1]
    return chosen


def _alerts_in_week(monday: dt.date, sunday: dt.date):
    path = ROOT / "logs" / "alerts.log"
    if not path.exists():
        return None, []
    kept = []
    for ln in path.read_text().splitlines():
        if not ln.startswith("[") or len(ln) < 12:
            continue
        day_s = ln[1:11]
        try:
            day = dt.date.fromisoformat(day_s)
        except ValueError:
            continue
        if monday <= day <= sunday:
            kept.append(ln)
    return path, kept


def _market():
    try:
        from bot import fetch_bars, validate
        now = dt.datetime.now(dt.timezone.utc)
        done = validate(fetch_bars(now), now)
        return done, None
    except Exception as e:  # noqa
        return None, f"{type(e).__name__}: {e}"


def _recompute(bars):
    close = [b["c"] for b in bars]
    high = [b["h"] for b in bars]
    low = [b["l"] for b in bars]
    avg, subs = composite(close, high, low, DEFAULT_LOOKBACKS)
    out = {}
    for i, b in enumerate(bars):
        day = dt.datetime.fromtimestamp(b["ts"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
        out[day] = {
            "target": target_from_avg(avg[i], "binary"),
            "subs": {n: subs[j][i] for j, n in enumerate(DEFAULT_LOOKBACKS)},
            "close": b["c"],
        }
    return out


def _subs_match(logged, computed) -> bool:
    for n in DEFAULT_LOOKBACKS:
        raw = logged.get(str(n), logged.get(n))
        if raw is None or int(raw) != int(computed[n]):
            return False
    return True


def _p3_confirmed() -> bool:
    path = ROOT / "docs" / "ops_log.md"
    if not path.exists():
        return False
    return "P3発火テスト: 成功" in path.read_text()


def build(as_of: dt.date | None = None):
    records = _load_jsonl(ROOT / "logs" / "decisions.jsonl")
    if not records:
        raise SystemExit("logs/decisions.jsonl が空")
    if as_of is not None:
        records = [r for r in records if r.get("bar_utc") and r["bar_utc"] <= as_of.isoformat()]
    bars = sorted({r["bar_utc"] for r in records if r.get("bar_utc")})
    latest = dt.date.fromisoformat(bars[-1])
    year, week, monday, sunday = _week_of(latest)
    week_records = [r for r in records if r.get("bar_utc") and monday.isoformat() <= r["bar_utc"] <= latest.isoformat()]
    prim = _primary(week_records)
    eval_end = latest
    eval_days = list(_dates(EVAL_START, eval_end))
    have = {r["bar_utc"] for r in records}
    missing = [d.isoformat() for d in eval_days if d.isoformat() not in have]
    dup = []
    by_bar = {}
    for r in records:
        by_bar.setdefault(r.get("bar_utc"), []).append(r)
    for bar, rows in sorted(by_bar.items()):
        mains = [r for r in rows if not str(r.get("action", "")).startswith("SKIP")]
        if len(mains) > 1:
            dup.append(bar)
    skips = [r for r in week_records if str(r.get("action", "")).startswith("SKIP")]
    alert_path, alert_lines = _alerts_in_week(monday, sunday)
    market, market_err = _market()
    recomputed = _recompute(market) if market else {}
    mismatches = []
    checked = []
    if recomputed:
        for bar, r in _primary(records).items():
            if bar < EVAL_START.isoformat() or bar > latest.isoformat():
                continue
            got = recomputed.get(bar)
            if not got:
                continue
            ok_t = abs(float(r.get("target_weight", -1)) - got["target"]) < 1e-9
            ok_s = _subs_match(r.get("sub_signals") or {}, got["subs"])
            checked.append(bar)
            if not (ok_t and ok_s):
                mismatches.append((bar, r.get("target_weight"), got["target"], r.get("sub_signals"), got["subs"]))
    p1 = "充足" if not missing else "不足"
    if mismatches:
        p2 = "不一致"
    elif checked and not market_err:
        p2 = "一致"
    else:
        p2 = "未検証"
    p3 = "確認済み" if _p3_confirmed() else "未確認"
    p4_bad = []
    for d in eval_days:
        rows = [r for r in records if r.get("bar_utc") == d.isoformat()]
        if not any(r.get("run_jst") and r.get("bar_utc") and r.get("close") is not None for r in rows):
            p4_bad.append(d.isoformat())
    p4 = "充足" if not p4_bad else "不足"

    lines = []
    A = lines.append
    A(f"# 週次オペレーション報告 {year}-W{week:02d}")
    A("")
    A(f"- 作成日: {dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M JST')}")
    A("- 作り方: `weekly_report.py`（ルールベース。AI不使用。発注なし）")
    A(f"- この週: {monday.isoformat()} 〜 {sunday.isoformat()}。報告は最新の判定足 **{latest.isoformat()}** まで。")
    today_utc = dt.datetime.now(dt.timezone.utc).date()
    if today_utc > latest:
        nxt = latest + dt.timedelta(days=1)
        A(f"- 作成時点の UTC 日付は {today_utc.isoformat()}。次の確定足 {nxt.isoformat()} の判定行はまだ無い。")
    A("- 評価の起点は v1 の最初の判定足 2026-12-04。この報告は合格基準を変えない。途中経過であり、4週間の最終判定ではない。")
    A("")
    A("## 今週の判定")
    A("")
    if not week_records:
        A("この週の判定行はない。")
    else:
        A("| 足 (UTC) | 終値 | シグナル | 目標ウェイト | サブ 20/55/100 | アクション | 実行 (JST) |")
        A("|---|---|---|---|---|---|---|")
        for r in week_records:
            subs = r.get("sub_signals") or {}
            sub_s = "/".join(str(subs.get(k, subs.get(int(k), ""))) for k in ("20", "55", "100"))
            A(f"| {r.get('bar_utc')} | {_yen(r.get('close'))} | {_signal(r.get('target_weight'))} | {r.get('target_weight')} | {sub_s} | {r.get('action')} | {r.get('run_jst')} |")
    A("")
    A("SKIP は同じ足の再実行で、二度目の売買ではない。")
    A("")
    A("## ペーパー評価額と買い持ち")
    A("")
    A("買い持ちは最初の判定足 2026-12-04 の終値 7,332,087 円を 1,000,000 円として、その足の終値で引き伸ばした額（`bh_equity_jpy`）。売買コストは入れない。")
    A("")
    A("| 足 (UTC) | ペーパー equity_jpy | 買い持ち bh_equity_jpy | 差（ペーパー − 買い持ち） |")
    A("|---|---|---|---|")
    for bar in sorted(prim):
        if bar < monday.isoformat() or bar > latest.isoformat():
            continue
        r = prim[bar]
        eq = r.get("equity_jpy")
        bh = r.get("bh_equity_jpy")
        diff = "" if eq is None or bh is None else _yen(float(eq) - float(bh))
        A(f"| {bar} | {_yen(eq)} | {_yen(bh)} | {diff} |")
    A("")
    A("## 実行の遅れ")
    A("")
    A("遅れは、実行開始からその足の予定時刻（確定翌日の 00:10 UTC）を引いた分。SKIP も同じ 00:10 を基準にする（リトライ予定の 00:40 より 30 分早く数える）。Actions の run 開始がログの時刻と 10 分以内ならそれを使い、無ければログの `run_jst`。")
    A("")
    starts = _paper_run_starts()
    delays = []
    A("| 足 | 実行 (UTC) | 出典 | 遅れ (分) | 確定からの経過 (分) | 次の確定までの余裕 (分) |")
    A("|---|---|---|---|---|---|")
    for r in week_records:
        bar = r.get("bar_utc")
        if not bar or not r.get("run_jst"):
            continue
        run_utc, source = _choose_start(r, starts)
        late = delay_minutes(run_utc, bar)
        close_at = scheduled_at(bar) - dt.timedelta(minutes=10)
        age = (run_utc - close_at).total_seconds() / 60.0
        slack = ((close_at + dt.timedelta(days=1)) - run_utc).total_seconds() / 60.0
        delays.append(late)
        A(f"| {bar} {r.get('action')} | {run_utc.strftime('%Y-%m-%d %H:%M')} | {source} | {late:.1f} | {age:.1f} | {slack:.1f} |")
    A("")
    if delays:
        over_2h = sum(1 for x in delays if x > 120)
        over_12h = sum(1 for x in delays if x > 720)
        A(f"- 件数: {len(delays)}　最大: {max(delays):.1f} 分　中央値: {median(delays):.1f} 分")
        A(f"- 2時間超: {over_2h} 件　12時間超: {over_12h} 件")
    else:
        A("この週に時刻のある判定行はない。")
    A("")
    A("鮮度の余裕は、その実行から次の 00:00 UTC（次の足の確定）までの分数。ここを過ぎて新しい足が取れないと STALE になる。")
    A("")
    A("## 終値の乖離")
    A("")
    A("ログの終値と、週次スクリプトが bitbank 公開ローソク足を取り直した終値。絶対差と、取り直し終値に対する %。0.1% を超えたら要確認。")
    A("")
    try:
        public = _public_closes([r["bar_utc"] for r in week_records if r.get("bar_utc")])
        pub_err = None
    except Exception as e:  # noqa
        public = {}
        pub_err = f"{type(e).__name__}: {e}"
    flagged = []
    if public:
        A("| 足 | ログ終値 | 再取得終値 | 絶対差 | % | |")
        A("|---|---|---|---|---|---|")
        seen_px = set()
        for r in week_records:
            bar = r.get("bar_utc")
            if not bar or bar in seen_px or r.get("close") is None:
                continue
            seen_px.add(bar)
            api = public.get(bar)
            if api is None:
                A(f"| {bar} | {_yen(r.get('close'))} |  |  |  | 未取得 |")
                continue
            diff = abs(float(r["close"]) - api)
            pct = diff / api * 100 if api else 0
            mark = "要確認" if pct > 0.1 else ""
            if mark:
                flagged.append(bar)
            A(f"| {bar} | {_yen(r.get('close'))} | {_yen(api)} | {_yen(diff)} | {pct:.4f}% | {mark} |")
        A("")
        A("0.1% 超: " + ("なし" if not flagged else ", ".join(flagged)))
    else:
        A("公開ローソク足を取り直せなかった。" + (f" ({pub_err})" if pub_err else ""))
    A("")
    A("## 欠落と重複")
    A("")
    A(f"- 評価開始 {EVAL_START.isoformat()} から最新足 {latest.isoformat()} まで、判定行が無い日: " + ("なし" if not missing else ", ".join(missing)))
    A("- 同じ足に SKIP 以外の判定が2行以上: " + ("なし" if not dup else ", ".join(dup)))
    if skips:
        A("- この週の再実行 SKIP: " + ", ".join(f"{r.get('bar_utc')} ({r.get('run_jst')})" for r in skips))
    else:
        A("- この週の再実行 SKIP: なし")
    A("")
    A("## アラート")
    A("")
    if alert_path is None:
        A("`logs/alerts.log` はリポジトリに無い。この週の記録されたアラートはなし。")
    elif not alert_lines:
        A("この週の日時に当たる行は `logs/alerts.log` に無い。")
    else:
        A("```")
        A("\n".join(alert_lines))
        A("```")
    A("")
    A("## v1 仮想運用の合格条件（途中）")
    A("")
    A("基準の文言は `docs/acceptance_criteria.md` セクション2。ここでの状態は今日までの途中経過。")
    A("")
    A("| # | 条件 | 状態 |")
    A("|---|---|---|")
    A(f"| P1 | 判定の欠落ゼロ | {p1}。" + ("穴: " + ", ".join(missing) if missing else f" {EVAL_START.isoformat()} 〜 {latest.isoformat()} の各日に判定行がある。") + " |")
    if p2 == "一致":
        p2_note = f"公開APIの確定足で `strategy.py` を再計算し、{len(checked)} 本の目標ウェイトとサブシグナルがログと一致。"
    elif p2 == "不一致":
        p2_note = "再計算とログが一致しない足がある。下の表。"
    else:
        p2_note = "同じ足の高値・安値を取り直せなかったため、再計算していない。" + (f" ({market_err})" if market_err else "")
    A(f"| P2 | シグナルがバックテストロジックと100%一致 | {p2}。{p2_note} |")
    A(f"| P3 | 失敗・STALE通知の発火をテストで確認済み | {p3}。`docs/ops_log.md` に「P3発火テスト: 成功」があるときだけ確認済み。 |")
    A(f"| P4 | 毎日、判定時刻・判定足・終値が残っている | {p4}。" + ("足りない日: " + ", ".join(p4_bad) if p4_bad else " 各日の行に run_jst / bar_utc / close がある。") + " |")
    A("")
    if mismatches:
        A("### 不一致の足")
        A("")
        A("| 足 | ログの目標 | 再計算 | ログのサブ | 再計算のサブ |")
        A("|---|---|---|---|---|")
        for bar, lt, ct, ls, cs in mismatches:
            A(f"| {bar} | {lt} | {ct} | {ls} | {cs} |")
        A("")
    if market and recomputed:
        A("再計算に使った確定足の終値（ログの終値と並べる）:")
        A("")
        A("| 足 | ログの終値 | 再取得の終値 |")
        A("|---|---|---|")
        for bar in sorted(prim):
            got = recomputed.get(bar)
            if not got:
                continue
            A(f"| {bar} | {_yen(prim[bar].get('close'))} | {_yen(got['close'])} |")
        A("")
    A("P1〜P4 が評価期間の終わり（2027-01-01）まで満たすかは、この週の報告だけでは決まらない。")
    text = "\n".join(lines) + "\n"
    dest = ROOT / "reports" / "weekly" / f"{year}-W{week:02d}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)
    print("wrote", dest)
    print("P1", p1, "P2", p2, "P3", p3, "P4", p4)
    return 2 if mismatches else 0


if __name__ == "__main__":
    as_of = None
    if len(sys.argv) == 3 and sys.argv[1] == "--as-of":
        as_of = dt.date.fromisoformat(sys.argv[2])
    sys.exit(build(as_of))
