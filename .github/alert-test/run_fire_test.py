#!/usr/bin/env python3
"""P3 の発火テスト。

既定: notify.alert で TEST を送り、続けて人工的に古い足で bot の STALE 経路を踏む。
どちらも本番の state/ と logs/ には書かない。

--stale-only: Issue を作らず、STALE が終了コード 2 になることだけ見る（CI 用）。
"""
import datetime as dt
import hashlib, os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST_TITLE = "[ERROR] btc-trend: TEST: 通知経路の発火テスト"
STALE_TITLE = "[ERROR] btc-trend: データ異常（古い/欠損）: 売買せず終了"


def _digest(path: Path) -> str:
    if not path.exists():
        return "missing"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot():
    return (
        _digest(ROOT / "state" / "paper_state.json"),
        _digest(ROOT / "state" / "last_ok.json"),
        _digest(ROOT / "logs" / "decisions.jsonl"),
        _digest(ROOT / "state" / "halt.json"),
        _digest(ROOT / "state" / "failure_streak.json"),
    )


def _list_issues():
    import json, urllib.request
    from urllib.parse import urlencode
    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
    qs = urlencode({"state": "open", "labels": "alert", "per_page": "100"})
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues?{qs}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "btc-trend/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    return [i for i in data if "pull_request" not in i]


def _gh(method: str, url: str, payload=None):
    import json, urllib.request, urllib.error
    token = os.environ["GITHUB_TOKEN"]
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
        raise SystemExit(f"GitHub API {e.code} {method} {url.split('?')[0]}: {e.read()[:300]!r}") from None


def _close_issue(item, comment: str) -> None:
    repo = os.environ["GITHUB_REPOSITORY"]
    num = item["number"]
    base = f"https://api.github.com/repos/{repo}/issues/{num}"
    _gh("POST", base + "/comments", {"body": comment})
    _gh("PATCH", base, {"state": "closed", "state_reason": "completed"})
    print(f"CLOSED_ISSUE_URL={item['html_url']}")


def _wait_issue(title: str):
    last = []
    for _ in range(6):
        last = _list_issues()
        for item in last:
            if item.get("title") == title:
                return item
        time.sleep(2)
    titles = [i.get("title") for i in last]
    raise SystemExit(f"open alert issue not found: {title}\nseen: {titles}")


def _run_stale(home: Path, github: bool) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from make_stale_bars import bars
    import json
    home.mkdir(parents=True, exist_ok=True)
    data = home / "bars.json"
    data.write_text(json.dumps(bars()))
    env = os.environ.copy()
    env["BTC_TREND_HOME"] = str(home)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if not github:
        env["BTC_TREND_NO_ISSUE"] = "1"
        env.pop("GITHUB_TOKEN", None)
        env.pop("GITHUB_ACTIONS", None)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "bot.py"), "--dry-run", "--data-file", str(data)],
        cwd=ROOT, env=env, text=True,
    )
    print(proc.stdout or "", end="")
    print(proc.stderr or "", end="", file=sys.stderr)
    log = home / "logs" / "alerts.log"
    text = log.read_text() if log.exists() else ""
    if proc.returncode != 2:
        raise SystemExit(f"expected stale exit 2, got {proc.returncode}")
    if "STALE" not in text:
        raise SystemExit("stale alert was not written: " + text[-500:])
    if "GitHub issue通知失敗" in text and github:
        raise SystemExit(text)
    return proc.returncode


def main():
    stale_only = "--stale-only" in sys.argv
    before = _snapshot()
    if not stale_only:
        os.environ.setdefault("BTC_TREND_HOME", str(Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "p3-test-alert"))
        sys.path.insert(0, str(ROOT))
        from notify import alert
        alert(
            "ERROR",
            "TEST: 通知経路の発火テスト",
            "これは本番障害ではない。P3（失敗・STALE の通知が1回以上発火すること）の確認。"
            " 実口座もペーパー state も変更しない。",
        )
        test_issue = _wait_issue(TEST_TITLE)
        print("TEST_ISSUE_URL=" + test_issue["html_url"])
        logins = [a.get("login") for a in test_issue.get("assignees") or []]
        if "hondatakumi9811-beep" not in logins:
            raise SystemExit(f"TEST issue is not assigned to hondatakumi9811-beep: {logins}")
        print("TEST_ASSIGNEE=hondatakumi9811-beep")
        created = dt.datetime.fromisoformat(test_issue["created_at"].replace("Z", "+00:00"))
    home = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "p3-stale-home"
    _run_stale(home, github=not stale_only)
    if not stale_only:
        stale_issue = _wait_issue(STALE_TITLE)
        print("STALE_ISSUE_URL=" + stale_issue["html_url"])
        deadline = created + dt.timedelta(seconds=120)
        remain = (deadline - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if remain > 0:
            print(f"waiting {remain:.0f}s so the assignment listener can deliver")
            time.sleep(remain)
        _close_issue(test_issue, "P3 の発火テストで作られた Issue。本番障害ではない。担当へのアサインから約2分後に閉じる。")
        _close_issue(stale_issue, "P3 の発火テストで、人工的に古い足を渡して STALE（終了コード 2）を確認したときの Issue。市場データの異常ではない。本番の state は変更していない。")
    after = _snapshot()
    if before != after:
        raise SystemExit(f"real state changed: {before} -> {after}")
    print("real state untouched; stale exit 2")


if __name__ == "__main__":
    main()
