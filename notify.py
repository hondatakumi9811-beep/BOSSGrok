"""通知: 常にログ(logs/alerts.log)へ追記。
ALERT_WEBHOOK_URL があれば Webhook にも POST（WARN 以上。Discord / Slack 両対応）。
GitHub Actions 上の失敗・データ異常（ERROR / CRITICAL）は、ラベル alert の Issue を作るか、
同じ標題の open issue にコメントする。GITHUB_TOKEN と issues: write が必要。
INFO は Webhook にも Issue にも出さない。失敗しても bot 本体は止めない。標準ライブラリのみ。
意図的なライブ拒否（標題に「ライブ実行を拒否」）は Issue にしない。
"""
import json, os, datetime as dt, urllib.request, urllib.error
from pathlib import Path
from urllib.parse import urlencode

LOGDIR = Path(os.environ.get("BTC_TREND_HOME", Path(__file__).parent)) / "logs"
_ISSUE_LEVELS = {"ERROR", "CRITICAL"}
ALERT_ASSIGNEE = "hondatakumi9811-beep"


def _api() -> str:
    return os.environ.get("GITHUB_API", "https://api.github.com").rstrip("/")


def _now():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S JST")


def _redact(text: str) -> str:
    """ログや Actions の出力に Webhook URL を残さない（state/logs はリポジトリにコミットされる）。"""
    redacted = text
    for key in ("ALERT_WEBHOOK_URL", "HEALTHCHECK_URL", "GITHUB_TOKEN"):
        secret = os.environ.get(key, "").strip()
        if secret:
            redacted = redacted.replace(secret, "<redacted>")
    return redacted


def _log_warn(text: str) -> None:
    LOGDIR.mkdir(parents=True, exist_ok=True)
    line = _redact(f"[{_now()}] [WARN] {text}")
    with open(LOGDIR / "alerts.log", "a") as f:
        f.write(line + "\n")
    print(line)


def _kind(level: str, title: str, kind: str | None) -> str:
    if kind:
        return kind
    if title.startswith("TEST"):
        return "test"
    if title.startswith("[遅延]"):
        return "delay"
    if "STALE" in title or "データ異常" in title:
        return "stale"
    if "デッドマン" in title or "watchdog" in title.lower():
        return "watchdog"
    if "停止" in title or "halt" in title.lower():
        return "halt"
    return "failure"


def _run_url() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if repo and run_id:
        return f"{server}/{repo}/actions/runs/{run_id}"
    return ""


def _gh(method: str, url: str, token: str, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "btc-trend/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        body = e.read()[:300]
        raise RuntimeError(f"GitHub API {e.code}: {body!r}") from None


def _issue_title(level: str, title: str) -> str:
    if title.startswith("[遅延]"):
        return title[:200]
    return f"[{level}] btc-trend: {title}"[:200]


def _issue_body(level: str, title: str, message: str) -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    run = f"{server}/{repo}/actions/runs/{run_id}" if repo and run_id else ""
    workflow = os.environ.get("GITHUB_WORKFLOW", "")
    ref = os.environ.get("GITHUB_REF", "")
    text = _redact(message or "")[:6000]
    lines = [
        f"**[{level}] {title}**",
        "",
        text,
        "",
        f"- 時刻: {_now()}",
        f"- workflow: {workflow}",
        f"- ref: {ref}",
    ]
    if run:
        lines.append(f"- run: {run}")
    if title.startswith("TEST"):
        lines += ["", "これは本番障害ではない。通知経路の発火テスト。"]
    lines += ["", "同じ標題の open issue があるときは、新規作成せずコメントで更新する。"]
    return "\n".join(lines)


def _assignee_logins(item) -> list:
    return [a.get("login") for a in (item.get("assignees") or []) if a.get("login")]


def _pulse_assignee(token: str, repo: str, number: int, already: bool) -> None:
    """既に担当が付いているときは外して付け直し、issue-assigned を再度発火させる。"""
    url = f"{_api()}/repos/{repo}/issues/{number}/assignees"
    if already:
        _gh("DELETE", url, token, {"assignees": [ALERT_ASSIGNEE]})
    _gh("POST", url, token, {"assignees": [ALERT_ASSIGNEE]})


def _ensure_alert_label(token: str, repo: str) -> None:
    base = f"{_api()}/repos/{repo}/labels"
    try:
        _gh("GET", f"{base}/alert", token)
    except RuntimeError as e:
        if "404" not in str(e):
            raise
        _gh("POST", base, token, {
            "name": "alert",
            "color": "b60205",
            "description": "btc-trend の失敗・データ異常",
        })


def _upsert_alert_issue(token: str, repo: str, level: str, title: str, message: str) -> None:
    _ensure_alert_label(token, repo)
    want = _issue_title(level, title)
    body = _issue_body(level, title, message)
    qs = urlencode({"state": "open", "labels": "alert", "per_page": "100"})
    found = _gh("GET", f"{_api()}/repos/{repo}/issues?{qs}", token)
    match = None
    for item in found if isinstance(found, list) else []:
        if "pull_request" in item:
            continue
        if item.get("title") == want:
            match = item
            break
    if match:
        _gh("POST", match["comments_url"], token, {"body": body})
        already = ALERT_ASSIGNEE in _assignee_logins(match)
        _pulse_assignee(token, repo, match["number"], already)
        print(f"GitHub issue updated: {match.get('html_url')} assignee={ALERT_ASSIGNEE}")
        return
    created = _gh("POST", f"{_api()}/repos/{repo}/issues", token, {
        "title": want,
        "body": body,
        "labels": ["alert"],
        "assignees": [ALERT_ASSIGNEE],
    })
    if ALERT_ASSIGNEE not in _assignee_logins(created) and created.get("number"):
        _pulse_assignee(token, repo, created["number"], already=False)
    print(f"GitHub issue created: {created.get('html_url')} assignee={ALERT_ASSIGNEE}")


def _actions_issue(level: str, title: str, message: str) -> None:
    """Actions 上の失敗・STALE だけ Issue にする。手元実行や INFO/WARN は何もしない。"""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    if os.environ.get("BTC_TREND_NO_ISSUE") == "1":
        return
    if level not in _ISSUE_LEVELS:
        return
    if "ライブ実行を拒否" in title:
        return
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or "/" not in repo:
        return
    try:
        _upsert_alert_issue(token, repo, level, title, message)
    except Exception as e:  # noqa
        _log_warn(f"GitHub issue通知失敗: {e}")


def alert(level: str, title: str, message: str = "", *, kind: str | None = None, bar: str | None = None) -> None:
    """level: INFO / WARN / ERROR / CRITICAL。kind と bar は Webhook の JSON に載る。"""
    LOGDIR.mkdir(parents=True, exist_ok=True)
    line = _redact(f"[{_now()}] [{level}] {title} :: {message}")
    with open(LOGDIR / "alerts.log", "a") as f:
        f.write(line + "\n")
    print(line)
    url = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
    if url and level != "INFO":
        text = _redact(f"**[{level}] btc-trend: {title}**\n{message}")[:1900]
        payload = {
            "level": level,
            "kind": _kind(level, title, kind),
            "bar": bar,
            "message": _redact(message or title),
            "run_url": _run_url(),
            "repo": os.environ.get("GITHUB_REPOSITORY", ""),
            "content": text,
            "text": text,
        }
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "btc-trend/1.0"})
            urllib.request.urlopen(req, timeout=15).read()
        except Exception as e:  # noqa
            with open(LOGDIR / "alerts.log", "a") as f:
                f.write(_redact(f"[{_now()}] [WARN] webhook送信失敗: {e}") + "\n")
    _actions_issue(level, title, message)


def ping_healthcheck(ok: bool = True) -> None:
    """HEALTHCHECK_URL (例: https://hc-ping.com/<uuid>) があれば成功時にping、失敗時は /fail へ。
    外部のデッドマンスイッチ: ping が途絶えるとサービス側が通知してくれる（箱ごと止まっても気づける）。"""
    url = os.environ.get("HEALTHCHECK_URL", "").strip()
    if not url:
        return
    try:
        urllib.request.urlopen(url if ok else url.rstrip("/") + "/fail", timeout=15).read()
    except Exception as e:  # noqa
        alert("WARN", "healthcheck ping失敗", _redact(str(e)))
