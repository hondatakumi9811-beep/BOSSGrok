"""通知: 常にログ(logs/alerts.log)へ追記。環境変数 ALERT_WEBHOOK_URL があれば Webhook にもPOST。
Discord Webhook形式({"content": ...})とSlack形式({"text": ...})の両方のキーを送る。
失敗してもbot本体は止めない（Webhook送信エラーはalerts.logに記録）。標準ライブラリのみ。"""
import json, os, datetime as dt, urllib.request
from pathlib import Path

LOGDIR = Path(os.environ.get("BTC_TREND_HOME", Path(__file__).parent)) / "logs"


def _now():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S JST")


def _redact(text: str) -> str:
    """ログや Actions の出力に Webhook URL を残さない（state/logs はリポジトリにコミットされる）。"""
    redacted = text
    for key in ("ALERT_WEBHOOK_URL", "HEALTHCHECK_URL"):
        secret = os.environ.get(key, "").strip()
        if secret:
            redacted = redacted.replace(secret, "<redacted>")
    return redacted


def alert(level: str, title: str, message: str = "") -> None:
    """level: INFO / WARN / ERROR / CRITICAL"""
    LOGDIR.mkdir(parents=True, exist_ok=True)
    line = _redact(f"[{_now()}] [{level}] {title} :: {message}")
    with open(LOGDIR / "alerts.log", "a") as f:
        f.write(line + "\n")
    print(line)
    url = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
    if url and level != "INFO":
        text = _redact(f"**[{level}] btc-trend: {title}**\n{message}")[:1900]
        try:
            req = urllib.request.Request(url, data=json.dumps({"content": text, "text": text}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "btc-trend/1.0"})
            urllib.request.urlopen(req, timeout=15).read()
        except Exception as e:  # noqa
            with open(LOGDIR / "alerts.log", "a") as f:
                f.write(_redact(f"[{_now()}] [WARN] webhook送信失敗: {e}") + "\n")


def ping_healthcheck(ok: bool = True) -> None:
    """HEALTHCHECK_URL (例: https://hc-ping.com/<uuid>) があれば成功時にping、失敗時は /fail へ。
    外部のデッドマンスイッチ: ping が途絶えるとサービス側が通知してくれる（箱ごと止まっても検知できる）。"""
    url = os.environ.get("HEALTHCHECK_URL", "").strip()
    if not url:
        return
    try:
        urllib.request.urlopen(url if ok else url.rstrip("/") + "/fail", timeout=15).read()
    except Exception as e:  # noqa
        alert("WARN", "healthcheck ping失敗", _redact(str(e)))
