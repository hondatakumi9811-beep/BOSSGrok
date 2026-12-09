"""停止フラグ。売買ルールの数値は v1 のまま。ここは「いつ売買を止めるか」だけ。

state/halt.json があるあいだはペーパーも実弾も注文しない。
消すのは人がコミットしたときだけ。このモジュールは自分では消さない。
"""
import datetime as dt
import json
import os
from pathlib import Path

from strategy import DEFAULT_LOOKBACKS, composite, target_from_avg

# v1 セクション4。変えない。
S1_DD = -0.35
S2_DD = -0.626          # -62.6%。「超える」のでこれより深いときだけ
S5_FLOOR_JPY = 10_000   # 実弾2万円の -50%
S4_DAYS = 365
# 先頭が最優先。終了 > 戦略撤退 > S3 > S4 > 一時停止。
PRIORITY = ("S5", "S2", "S3", "S4", "S1")
# S1/S2/S4/S5 は全量を現金にしてから halt.json を書く。
# S3（連続失敗・鮮度異常・シグナル不一致）は売らない。実行やデータの経路が
# 壊れているので、未検証の価格で手仕舞いするのは危険。アラートを出して人が決める。
LIQUIDATING_CONDITIONS = ("S1", "S2", "S4", "S5")
# 前提死は S1〜S5 の優先順の外。S のフラグが既にあるときは上書きしない。
PREMISE_IDS = ("PREMISE_DEAD_P1", "PREMISE_DEAD_P2", "PREMISE_DEAD_P3")


def _home() -> Path:
    return Path(os.environ.get("BTC_TREND_HOME", Path(__file__).resolve().parent))


def halt_path() -> Path:
    return _home() / "state" / "halt.json"


def streak_path() -> Path:
    return _home() / "state" / "failure_streak.json"


def load_halt():
    path = halt_path()
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    if not data or not data.get("condition"):
        return None
    return data


def set_halt(condition: str, reason: str, triggered_at: dt.datetime | None = None, liquidation_failed: bool = False):
    """より優先の条件だけが既存のフラグを上書きする。手仕舞い失敗は印だけ残す。"""
    if condition not in PRIORITY and condition not in PREMISE_IDS:
        raise ValueError(condition)
    current = load_halt()
    if current:
        cur = current["condition"]
        if cur in PRIORITY and condition in PRIORITY:
            if PRIORITY.index(condition) >= PRIORITY.index(cur):
                return current
        elif cur in PRIORITY:
            return current
        elif condition in PRIORITY:
            pass
        else:
            return current
    when = triggered_at or dt.datetime.now(dt.timezone.utc)
    data = {
        "condition": condition,
        "reason": reason,
        "triggered_at": when.isoformat(),
    }
    if liquidation_failed:
        data["liquidation_failed"] = True
    path = halt_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(path)
    return data


def choose_condition(ids) -> str | None:
    for cid in PRIORITY:
        if cid in ids:
            return cid
    return None


def note_failure(day: dt.date) -> int:
    """UTC日付の実行失敗。同じ日は1回。翌日まで続いたら2日連続で S3。"""
    path = streak_path()
    data = {"count": 0, "last_day": None}
    if path.exists():
        data.update(json.loads(path.read_text()))
    last = data.get("last_day")
    day_s = day.isoformat()
    if last == day_s:
        return int(data["count"])
    if last:
        prev = dt.date.fromisoformat(last)
        count = int(data["count"]) + 1 if day == prev + dt.timedelta(days=1) else 1
    else:
        count = 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"count": count, "last_day": day_s}, ensure_ascii=False))
    if count >= 2:
        # S3 はここでフラグだけ書く。売らない（この経路は価格を検証できていない）。
        set_halt("S3", f"実行失敗が{count}日連続（{day_s}）")
    return count


def note_success() -> None:
    """実行そのものが完了した。停止フラグは消さない。"""
    path = streak_path()
    if path.exists():
        path.unlink()


def _subs_of(subs, index):
    return {n: int(subs[j][index]) for j, n in enumerate(DEFAULT_LOOKBACKS)}


def recompute_last(close, high, low, mode="binary"):
    avg, subs = composite(close, high, low, DEFAULT_LOOKBACKS)
    return float(target_from_avg(avg[-1], mode)), _subs_of(subs, -1)


def mismatch_reason(paper_target, paper_subs, close, high, low, mode="binary") -> str | None:
    """ペーパーが採ったシグナルと、同じ足の strategy.py 再計算が違えば理由を返す。"""
    target, subs = recompute_last(close, high, low, mode)
    logged = {}
    for n in DEFAULT_LOOKBACKS:
        raw = (paper_subs or {}).get(n, (paper_subs or {}).get(str(n)))
        logged[n] = None if raw is None else int(raw)
    target_ok = abs(float(paper_target) - target) < 1e-9
    subs_ok = logged == subs
    if target_ok and subs_ok:
        return None
    return f"シグナル不一致: ペーパー目標={paper_target} サブ={logged} / 再計算目標={target} サブ={subs}"


def drawdown_conditions(dd: float):
    out = []
    if dd < S2_DD:
        out.append(("S2", f"ピークからの下落 {dd:.1%} が -62.6% を超えた"))
    if dd <= S1_DD:
        out.append(("S1", f"ピークからの下落 {dd:.1%} が -35% に達した"))
    return out


def s4_reason(history) -> str | None:
    """history: (equity, bh_equity) を古い順。365点未満では不成立。"""
    if history is None or len(history) < S4_DAYS:
        return None
    window = list(history)[-S4_DAYS:]
    eq0, bh0 = window[0]
    eq1, bh1 = window[-1]
    if eq0 <= 0 or bh0 <= 0:
        return None

    def max_dd(xs):
        peak = xs[0]
        worst = 0.0
        for x in xs:
            peak = max(peak, x)
            worst = min(worst, x / peak - 1)
        return worst

    strat_ret = eq1 / eq0 - 1
    bh_ret = bh1 / bh0 - 1
    strat_dd = max_dd([p[0] for p in window])
    bh_dd = max_dd([p[1] for p in window])
    if strat_ret < bh_ret and strat_dd < bh_dd:
        return "直近12か月で買い持ちに負け、かつ最大DDも買い持ちより深い"
    return None


def s5_reason(equity: float, is_live: bool) -> str | None:
    if is_live and equity <= S5_FLOOR_JPY:
        return "実弾2万円の評価額が1万円以下"
    return None


def assess_stops(equity, peak, paper_target, paper_subs, close, high, low, mode, is_live, history):
    """該当する停止条件のうち最優先の (id, reason)。無ければ None。ファイルは書かない。"""
    found = []
    mm = mismatch_reason(paper_target, paper_subs, close, high, low, mode)
    if mm:
        found.append(("S3", mm))
    if peak and peak > 0:
        found.extend(drawdown_conditions(equity / peak - 1))
    s4 = s4_reason(history)
    if s4:
        found.append(("S4", s4))
    s5 = s5_reason(equity, is_live)
    if s5:
        found.append(("S5", s5))
    cid = choose_condition([c for c, _ in found])
    if not cid:
        return None
    return cid, dict(found)[cid]
