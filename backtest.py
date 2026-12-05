#!/usr/bin/env python3
"""BTC/JPY 日足トレンドフォローのバックテスト。結果は results/ に保存。
前提: シグナルは日足確定(UTC0:00=JST9:00)の終値で判定し、翌日の始値(≒判定直後の成行)で約定。
コスト: 片道 = テイカー手数料0.10% + スリッページ0.10% = 0.20%（bitbank BTC/JPY現物。メイカー0%は使わない）。
評価の主指標(事前固定): Sharpe / Calmar / 最大DD。CAGRは参考。
"""
import sys, json
from pathlib import Path
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from strategy import composite, target_from_avg

ROOT = Path(__file__).parent
RES = ROOT / "results"; RES.mkdir(exist_ok=True)
START = "2018-01-01"          # 実取引出来高のあるデータ(2017〜)+ウォームアップ。2018年の下げ相場を含める
FEE = 0.0010; SLIP = 0.0010   # 片道
COST = FEE + SLIP
DAYS = 365

def load():
    d = pd.read_csv(ROOT / "data/btc_jpy_1day.csv", parse_dates=["date_utc"]).set_index("date_utc")
    today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    d = d[d.index < today]          # 未確定の当日足は除外
    return d

def sma_cross_state(close, fast=50, slow=200):
    s = close.rolling(slow).mean(); f = close.rolling(fast).mean()
    return (f > s).astype(float).where(s.notna(), 0.0)

def simulate(d, w_signal, cost=COST):
    """w_signal[t]: 日足tの終値で決めた目標比率。t+1の始値で約定。日次リターン系列を返す。"""
    o, c = d["open"].values, d["close"].values
    n = len(d)
    w = w_signal.values
    ret = np.zeros(n); pos = np.zeros(n); w_prev = 0.0
    for t in range(1, n):
        w_new = w[t - 1]
        r_gap = o[t] / c[t - 1] - 1          # 前日終値→当日始値（保有分）
        r_day = c[t] / o[t] - 1              # 始値→終値（新ポジション）
        ret[t] = w_prev * r_gap + w_new * r_day - cost * abs(w_new - w_prev)
        pos[t] = w_new; w_prev = w_new
    return pd.Series(ret, d.index), pd.Series(pos, d.index)

def metrics(ret, pos):
    eq = (1 + ret).cumprod()
    yrs = len(ret) / DAYS
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    dd = eq / eq.cummax() - 1
    mdd = dd.min()
    sharpe = ret.mean() / ret.std() * np.sqrt(DAYS) if ret.std() > 0 else 0
    chg = pos.diff().fillna(pos.iloc[0])
    return dict(CAGR=cagr, MDD=mdd, Sharpe=sharpe, Calmar=cagr / abs(mdd) if mdd else np.nan,
                Vol=ret.std() * np.sqrt(DAYS), Trades=int((chg != 0).sum()),
                RoundTrips=int((chg > 0).sum()), InMarket=float((pos > 0).mean()),
                Final=eq.iloc[-1])

def year_returns(ret):
    return ((1 + ret).groupby(ret.index.year).prod() - 1)

def trades_binary(d, pos):
    """pos(0/1)から 往復トレード一覧(エントリ日, エグジット日, 価格, 損益%)を作る。コスト込み。"""
    o = d["open"]; out = []; inpos = False
    p = pos.values; idx = d.index
    for t in range(len(d)):
        if p[t] > 0 and not inpos:
            inpos = True; ed = idx[t]; ep = o.iloc[t] * (1 + SLIP)
        elif p[t] == 0 and inpos:
            inpos = False; xp = o.iloc[t] * (1 - SLIP)
            out.append((ed, idx[t], ep, xp, (xp * (1 - FEE)) / (ep * (1 + FEE)) - 1))
    if inpos:
        out.append((ed, None, ep, d["close"].iloc[-1], d["close"].iloc[-1] * (1 - FEE) * (1 - SLIP) / (ep * (1 + FEE)) - 1))
    return pd.DataFrame(out, columns=["entry", "exit", "entry_px", "exit_px", "ret"])

def tax_sim(d, trades, rate, loss_carry_years=0, start_capital=1_000_000):
    """全額売買の往復トレードに対する税引後。利確(円転)ごとに課税対象、年末にその年の実現益を集計して納税(簡略)。
    rate=0.55: 雑所得(最大税率想定, 損失の繰越なし, 年内は損益通算)。
    rate=0.20: 将来の申告分離課税(損失は3年繰越)。納税は年末に口座から比例的に差し引く簡略モデル。"""
    s = 1.0; carry = {}; gains = {}; paid = 0.0
    events = []
    for _, r in trades.iterrows():
        xdate = r["exit"] if r["exit"] is not None and not pd.isna(r["exit"]) else d.index[-1]
        events.append((xdate, r["entry_px"], r["exit_px"], r["ret"], r["exit"] is None or pd.isna(r["exit"])))
    # 口座価値(税引前正規化)をトレード間で複利。s=納税による縮小係数
    eq_pre = 1.0; ev_i = 0; years = sorted(set(d.index.year))
    acct = start_capital; gains_year = {}
    # 単純化: トレード損益率に税前後の縮小は影響しないので、口座を逐次更新
    cur_year = None
    def pay(y, acct):
        g = gains_year.get(y, 0.0)
        if rate == 0.55:
            taxable = max(0.0, g)
        else:
            if g < 0: carry[y] = -g; taxable = 0
            else:
                taxable = g
                for yy in sorted(list(carry)):
                    if y - yy <= loss_carry_years and taxable > 0:
                        u = min(carry[yy], taxable); carry[yy] -= u; taxable -= u
                        if carry[yy] <= 1e-9: del carry[yy]
        return acct - rate * taxable, rate * taxable
    last_year_done = None
    for xdate, ep, xp, r, open_trade in events:
        y = xdate.year
        while cur_year is not None and cur_year < y:
            acct, t_ = pay(cur_year, acct); paid += t_; cur_year += 1
        if cur_year is None: cur_year = y
        if open_trade: continue   # 未決済ポジションは未実現(課税なし)
        gain = acct * r; acct += gain
        gains_year[y] = gains_year.get(y, 0.0) + gain
    if cur_year is not None:
        acct, t_ = pay(cur_year, acct); paid += t_
    return acct, paid

def main():
    d_all = load()
    close, high, low = d_all["close"].tolist(), d_all["high"].tolist(), d_all["low"].tolist()
    sets = {"A: 20/55/100": (20, 55, 100), "B: 30/60/120": (30, 60, 120), "C: 20/50/100/200": (20, 50, 100, 200)}
    sigs = {}
    for name, lb in sets.items():
        avg, _ = composite(close, high, low, lb)
        a = pd.Series(avg, d_all.index)
        sigs[f"Donchian {name} 二択"] = a.map(lambda x: target_from_avg(x, "binary"))
        sigs[f"Donchian {name} 部分"] = a
    sigs["SMA 50/200 クロス(比較)"] = sma_cross_state(d_all["close"])
    sigs["Buy&Hold"] = pd.Series(1.0, d_all.index)
    d = d_all[d_all.index >= START]
    results = {}; rets = {}; poss = {}
    for k, s in sigs.items():
        # B&Hはデータ開始日に買って保有。シグナルは前日(2017-12-31)終値で決定→2018-01-01始値約定
        sd = s.loc[d_all.index >= pd.Timestamp(START) - pd.Timedelta(days=1)]
        dd = d_all[d_all.index >= pd.Timestamp(START) - pd.Timedelta(days=1)]
        r, p = simulate(dd, sd)
        r, p = r[r.index >= START], p[p.index >= START]
        if k == "Buy&Hold":   # 買い持ちは手数料・スリッページ1回(買い)のみ。売却は期末に未実現
            pass
        rets[k] = r; poss[k] = p; results[k] = metrics(r, p)
    # B&Hの取引数は「1回の買い」
    results["Buy&Hold"]["Trades"] = 1; results["Buy&Hold"]["RoundTrips"] = 1
    tbl = pd.DataFrame(results).T
    main_key = "Donchian A: 20/55/100 二択"

    out = []
    P = lambda s: out.append(s); print_ = P
    P(f"# バックテスト結果（{d.index[0].date()} 〜 {d.index[-1].date()}, 日足確定ベース）\n")
    P(f"- コスト: 片道 手数料{FEE:.2%}(テイカー) + スリッページ{SLIP:.2%} = {COST:.2%}／約定は判定翌日の始値、レバなし・ショートなし")
    P("- 主指標(事前固定): Sharpe / Calmar / 最大DD。期間は実取引データのある2018年〜（2014〜2016は出来高0の参考値のため除外）\n")
    P("## 全体成績（税引前）\n")
    P("| 戦略 | CAGR | 最大DD | Sharpe | Calmar | 年率Vol | 売買回数(買+売) | 保有期間割合 | 最終倍率 |")
    P("|---|---|---|---|---|---|---|---|---|")
    for k, r in tbl.iterrows():
        P(f"| {k} | {r.CAGR:.1%} | {r.MDD:.1%} | {r.Sharpe:.2f} | {r.Calmar:.2f} | {r.Vol:.0%} | {int(r.Trades)} | {r.InMarket:.0%} | {r.Final:.1f}x |")
    yr = pd.DataFrame({k: year_returns(v) for k, v in rets.items()})
    P("\n## 年別リターン（税引前）\n")
    cols = list(yr.columns)
    P("| 年 | " + " | ".join(cols) + " |"); P("|---|" + "---|" * len(cols))
    for y, r in yr.iterrows():
        P(f"| {y}{'(〜12/3)' if y == d.index[-1].year else ''} | " + " | ".join(f"{v:.1%}" for v in r.values) + " |")

    # コスト感度（メイン）
    P("\n## コスト感度（メイン: Donchian A 二択）\n")
    P("| 片道コスト | CAGR | 最大DD | Sharpe | Calmar |"); P("|---|---|---|---|---|")
    dd0 = d_all[d_all.index >= pd.Timestamp(START) - pd.Timedelta(days=1)]
    s0 = sigs[main_key].loc[dd0.index]
    for c in (0.0, 0.001, 0.002, 0.004):
        r, p = simulate(dd0, s0, cost=c); r, p = r[r.index >= START], p[p.index >= START]
        m = metrics(r, p)
        P(f"| {c:.2%} | {m['CAGR']:.1%} | {m['MDD']:.1%} | {m['Sharpe']:.2f} | {m['Calmar']:.2f} |")

    # トレード一覧とダマし分析
    tr = trades_binary(d, poss[main_key])
    tr.to_csv(RES / "trades_main.csv", index=False)
    P("\n## メイン戦略のトレード統計\n")
    done = tr[tr["exit"].notna()]
    P(f"- 往復トレード: {len(tr)}回（うち決済済み{len(done)}回、年平均{len(tr)/ (len(d)/365):.1f}回） 勝率{(done.ret>0).mean():.0%} "
      f"平均利益{done.ret[done.ret>0].mean():.1%} 平均損失{done.ret[done.ret<=0].mean():.1%} 最大利益{done.ret.max():.1%} 最大損失{done.ret.min():.1%}")
    P("\n### 弱い相場のダマし分析（メイン戦略 vs 買い持ち）\n")
    P("| 期間 | 戦略リターン | B&Hリターン | 戦略最大DD | B&H最大DD | 往復(エントリ数) | うち負けトレード | 負けトレード累計損益(単純和) | 年末まで現金の日数割合 |")
    P("|---|---|---|---|---|---|---|---|---|")
    for lab, a, b in [("2018年(下落)", "2018-01-01", "2018-12-31"), ("2019年(横ばい〜回復)", "2019-01-01", "2019-12-31"),
                      ("2022年(下落)", "2022-01-01", "2022-12-31"), ("2023年上半期(底練り)", "2023-01-01", "2023-06-30"),
                      ("2025/10〜2026/12/3(直近)", "2025-10-01", "2026-12-03")]:
        rs, rb = rets[main_key][a:b], rets["Buy&Hold"][a:b]
        es, eb = (1 + rs).cumprod(), (1 + rb).cumprod()
        t = tr[(tr.entry >= a) & (tr.entry <= b)]
        loss = t[(t.ret <= 0) & t.exit.notna()]
        P(f"| {lab} | {es.iloc[-1]-1:.1%} | {eb.iloc[-1]-1:.1%} | {(es/es.cummax()-1).min():.1%} | {(eb/eb.cummax()-1).min():.1%} | {len(t)} | {len(loss)} | {loss.ret.sum():.1%} | {(poss[main_key][a:b]==0).mean():.0%} |")

    # 税引後
    P("\n## 税引後の見積もり（開始100万円、メイン戦略 二択 vs 買い持ち）\n")
    P("- 雑所得: 現行。最大税率55%(所得税+住民税)を想定、円転(利確)の都度対象・年内損益通算・損失繰越なし。")
    P("- 分離課税20%: 将来の制度変更を仮定。損失は3年繰越。")
    P("- 買い持ちは期末に全売却した場合の課税（売らなければ未実現で課税なし）。納税は年末に支払う簡略モデル。\n")
    P("| 戦略 | 税前最終額 | 税前CAGR | 雑所得55% 最終額 | 55% CAGR | 分離20% 最終額 | 20% CAGR | 支払税額合計(55%/20%) | 往復回数/年 |")
    P("|---|---|---|---|---|---|---|---|---|")
    yrs = len(d) / 365
    for k in (main_key, "Donchian B: 30/60/120 二択", "Donchian C: 20/50/100/200 二択", "SMA 50/200 クロス(比較)"):
        t = trades_binary(d, poss[k]); pre = 1e6 * results[k]["Final"]
        a55, p55 = tax_sim(d, t, 0.55); a20, p20 = tax_sim(d, t, 0.20, 3)
        cg = lambda x: (x / 1e6) ** (1 / yrs) - 1
        P(f"| {k} | {pre:,.0f} | {cg(pre):.1%} | {a55:,.0f} | {cg(a55):.1%} | {a20:,.0f} | {cg(a20):.1%} | {p55:,.0f}/{p20:,.0f} | {len(t)/yrs:.1f} |")
    bh = 1e6 * results["Buy&Hold"]["Final"]
    for rate, lab in ((0.55, "55%"), (0.20, "20%")):
        pass
    bh55 = bh - 0.55 * max(0, bh - 1e6); bh20 = bh - 0.20 * max(0, bh - 1e6)
    P(f"| Buy&Hold(期末売却) | {bh:,.0f} | {(bh/1e6)**(1/yrs)-1:.1%} | {bh55:,.0f} | {(bh55/1e6)**(1/yrs)-1:.1%} | {bh20:,.0f} | {(bh20/1e6)**(1/yrs)-1:.1%} | {bh-bh55:,.0f}/{bh-bh20:,.0f} | 0.1(買1回) |")

    text = "\n".join(out)
    (RES / "backtest_report.md").write_text(text)
    tbl.to_csv(RES / "summary.csv"); yr.to_csv(RES / "yearly_returns.csv")
    print(text)

    # チャート
    fig, ax = plt.subplots(3, 1, figsize=(12, 11), gridspec_kw={"height_ratios": [3, 1.3, 0.8]}, sharex=True)
    for k, col, lw in [(main_key, "tab:red", 2), ("Donchian A: 20/55/100 部分", "tab:orange", 1), ("SMA 50/200 クロス(比較)", "tab:green", 1), ("Buy&Hold", "k", 1.5)]:
        e = (1 + rets[k]).cumprod(); ax[0].plot(e.index, e, label=k.replace("二択", "(binary, MAIN)" if k == main_key else "(binary)").replace("部分", "(partial)").replace("クロス(比較)", "cross"), color=col, lw=lw)
        ax[1].plot(e.index, e / e.cummax() - 1, color=col, lw=lw)
    ax[0].set_yscale("log"); ax[0].set_ylabel("Equity (start=1, log)"); ax[0].legend(); ax[0].grid(alpha=.3)
    ax[0].set_title("BTC/JPY daily trend following backtest (bitbank spot, fee 0.10% + slip 0.10% per side)")
    ax[1].set_ylabel("Drawdown"); ax[1].grid(alpha=.3)
    ax[2].fill_between(poss[main_key].index, poss[main_key], step="pre", color="tab:red", alpha=.5)
    ax[2].set_ylabel("Position (main)"); ax[2].set_ylim(0, 1.1)
    plt.tight_layout(); plt.savefig(ROOT / "equity_chart.png", dpi=120)
    print("chart saved")

if __name__ == "__main__":
    main()
