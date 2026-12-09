"""前提死-P1〜P3（合格基準 v1.1）。検出だけ。S1〜S5 の数値はここには無い。

P1: 直近180日のリターンで、戦略が買い持ちを 60 ポイントより多く下回り、かつ
    最大DDの圧縮（買い持ちの最大DDの絶対値 − 戦略の最大DDの絶対値）が 0 未満。
    180日分のリターンが無ければ「データ不足」で発火しない。
P2: いまの評価額の、ピークからの下落が -75.1% より深い（ちょうど -75.1% は発火しない）。
P3: 負け往復（リターン 0 以下）の末尾の連続が 7 本以上（ちょうど 7 で発火する）。
"""
P1_TRAIL_POINTS = 60.0
P1_WINDOW = 180
P2_DD = -0.751
P3_STREAK = 7


def _prod(returns) -> float:
    v = 1.0
    for r in returns:
        v *= 1.0 + float(r)
    return v - 1.0


def max_drawdown(equity) -> float:
    """評価額の列から、窓の中の最大DD（0 以下）。"""
    peak = float(equity[0])
    worst = 0.0
    for x in equity:
        x = float(x)
        if x > peak:
            peak = x
        if peak > 0:
            worst = min(worst, x / peak - 1.0)
    return worst


def _equity_curve(returns):
    eq = [1.0]
    for r in returns:
        eq.append(eq[-1] * (1.0 + float(r)))
    return eq


def trailing_window(strategy_returns, bh_returns):
    """直近180本の日次リターン。足りなければ None。"""
    if strategy_returns is None or bh_returns is None:
        return None
    if len(strategy_returns) < P1_WINDOW or len(bh_returns) < P1_WINDOW:
        return None
    s = list(strategy_returns)[-P1_WINDOW:]
    b = list(bh_returns)[-P1_WINDOW:]
    strat_ret = _prod(s)
    bh_ret = _prod(b)
    sdd = max_drawdown(_equity_curve(s))
    bdd = max_drawdown(_equity_curve(b))
    # 圧縮 = 買い持ち最大DDの大きさ − 戦略最大DDの大きさ。負なら戦略の方が深い。
    compression = abs(bdd) - abs(sdd)
    trail_pp = (bh_ret - strat_ret) * 100.0
    return {
        "trail_pp": trail_pp,
        "compression": compression,
        "strategy_return": strat_ret,
        "bh_return": bh_ret,
        "strategy_max_dd": sdd,
        "bh_max_dd": bdd,
    }


def current_drawdown(equity_now: float, peak: float) -> float:
    if peak is None or peak <= 0:
        return 0.0
    return float(equity_now) / float(peak) - 1.0


def losing_streak(trade_returns) -> int:
    """末尾から続く負け（リターン 0 以下）の本数。"""
    n = 0
    for r in reversed(list(trade_returns or [])):
        if float(r) <= 0:
            n += 1
        else:
            break
    return n


def round_trip_returns(trades) -> list:
    """BUY の支払額と、その後の SELL の受取額から往復リターンを作る。"""
    out = []
    cost = None
    for t in trades or []:
        side = t.get("side")
        if side == "BUY":
            cost = float(t.get("jpy") or 0.0)
        elif side == "SELL" and cost:
            out.append(float(t.get("jpy") or 0.0) / cost - 1.0)
            cost = None
    return out


def evaluate_premise_dead(strategy_returns, bh_returns, equity_now, peak, trade_returns) -> dict:
    """発火した ID のリストと、報告書用の数値。ファイルは読まない。"""
    window = trailing_window(strategy_returns, bh_returns)
    dd = current_drawdown(equity_now, peak)
    streak = losing_streak(trade_returns)
    fired = []
    if window is None:
        p1 = "insufficient_data"
        trail_pp = None
        compression = None
    else:
        trail_pp = window["trail_pp"]
        compression = window["compression"]
        # 60 ちょうど、圧縮 0 ちょうどは発火しない。浮動小数の端数では発火させない。
        if trail_pp > P1_TRAIL_POINTS + 1e-9 and compression < -1e-12:
            p1 = "fire"
            fired.append("P1")
        else:
            p1 = "ok"
    # -75.1% ちょうどは「より深い」に入らない。
    if dd < P2_DD - 1e-12:
        p2 = "fire"
        fired.append("P2")
    else:
        p2 = "ok"
    if streak >= P3_STREAK:
        p3 = "fire"
        fired.append("P3")
    else:
        p3 = "ok"
    return {
        "p1": p1,
        "trail_pp": trail_pp,
        "compression": compression,
        "p2": p2,
        "current_dd": dd,
        "p3": p3,
        "losing_streak": streak,
        "fired": fired,
        "window": window,
    }
