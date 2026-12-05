"""戦略ロジック（backtest.py と bot.py で共通）。標準ライブラリ+numpyなし、純Python。
Donchianブレイクアウト合成:
  各サブシグナル(N日): 終値 > 直近N日(当日除く)の最高値 で買い(ロング)、
                      終値 < 直近N//2日(当日除く)の最安値 で手仕舞い（現金へ）。それ以外は前の状態を維持。
  合成: サブシグナルの平均(0..1)。 mode="binary": 平均>=0.5 なら全額, それ以外は現金（本番メイン）
                                  mode="partial": 平均そのものを目標比率にする（比較用）
レバレッジなし・ショートなし（現物）。
"""
from typing import List, Sequence

DEFAULT_LOOKBACKS = (20, 55, 100)
BINARY_THRESHOLD = 0.5


def donchian_state(close: Sequence[float], high: Sequence[float], low: Sequence[float], n: int) -> List[int]:
    """各バーの終値時点でのサブシグナル状態(1=ロング, 0=現金)を返す。"""
    m = max(1, n // 2)
    st = 0
    out = []
    for t in range(len(close)):
        if t >= n and close[t] > max(high[t - n:t]):
            st = 1
        elif t >= m and close[t] < min(low[t - m:t]):
            st = 0
        out.append(st)
    return out


def composite(close, high, low, lookbacks=DEFAULT_LOOKBACKS):
    """合成平均(0..1)のリストと各サブ状態を返す。"""
    subs = [donchian_state(close, high, low, n) for n in lookbacks]
    avg = [sum(s[t] for s in subs) / len(subs) for t in range(len(close))]
    return avg, subs


def target_from_avg(avg: float, mode: str = "binary") -> float:
    if mode == "binary":
        return 1.0 if avg >= BINARY_THRESHOLD - 1e-12 else 0.0
    return float(avg)
