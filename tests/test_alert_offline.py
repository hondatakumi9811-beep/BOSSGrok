#!/usr/bin/env python3
"""遅れ判定と watchdog の Issue 作成。ローカルの偽 API だけ。GitHub には出さない。"""
import datetime as dt
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ASSIGNEE = "hondatakumi9811-beep"
ISSUES = []
EVENTS = []


class Handler(BaseHTTPRequestHandler):
    def _read(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode())

    def _send(self, code, payload):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        EVENTS.append(("GET", parsed.path))
        if parsed.path.endswith("/labels/alert"):
            self._send(200, {"name": "alert"})
            return
        if parsed.path.endswith("/issues"):
            self._send(200, list(ISSUES))
            return
        self._send(404, {})

    def do_POST(self):
        body = self._read()
        parsed = urlparse(self.path)
        EVENTS.append(("POST", parsed.path, body))
        if parsed.path.endswith("/issues") and "/comments" not in parsed.path and not parsed.path.endswith("/assignees"):
            number = len(ISSUES) + 1
            issue = {
                "number": number,
                "title": body.get("title"),
                "body": body.get("body"),
                "labels": body.get("labels"),
                "assignees": [{"login": a} for a in body.get("assignees") or []],
                "html_url": f"http://127.0.0.1/issues/{number}",
                "comments_url": f"http://127.0.0.1:{self.server.server_address[1]}/repos/o/r/issues/{number}/comments",
            }
            ISSUES.append(issue)
            self._send(201, issue)
            return
        if parsed.path.endswith("/assignees"):
            self._send(200, {"assignees": [{"login": ASSIGNEE}]})
            return
        if parsed.path.endswith("/comments"):
            self._send(201, {"id": 1})
            return
        self._send(201, {})

    def do_DELETE(self):
        EVENTS.append(("DELETE", urlparse(self.path).path, self._read()))
        self._send(200, {})

    def log_message(self, fmt, *args):
        return


def _creates():
    return [e for e in EVENTS if e[0] == "POST" and e[1].rstrip("/").endswith("/issues")]


def _assert_create(title_part, message_part):
    created = _creates()
    assert len(created) == 1, created
    body = created[0][2]
    assert title_part in body["title"], body["title"]
    assert body["labels"] == ["alert"], body["labels"]
    assert body["assignees"] == [ASSIGNEE], body["assignees"]
    assert message_part in body["body"], body["body"]


def test_late_bar(home: Path):
    log = home / "logs" / "decisions.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"bar_utc": "2026-12-07", "action": "HOLD"}) + "\n")
    import late_bar
    now = dt.datetime(2026, 12, 9, 4, 0, tzinfo=dt.timezone.utc)
    assert late_bar.due_bar(now) == "2026-12-08"
    assert late_bar.run(now) == 1
    _assert_create("[遅延] 当日判定未着地 2026-12-08", "2026-12-08")
    n = len(_creates())
    assert late_bar.run(now) == 1
    assert len(_creates()) == n


def test_watchdog(home: Path):
    ISSUES.clear()
    EVENTS.clear()
    state = home / "state"
    state.mkdir(parents=True, exist_ok=True)
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=31)
    (state / "last_ok.json").write_text(json.dumps({
        "finished_utc": old.isoformat(),
        "bar": "2026-12-01",
        "position": "LONG",
    }))
    import watchdog
    assert watchdog.main() == 2
    _assert_create("[CRITICAL] btc-trend: botが止まっています（デッドマンスイッチ）", "30")
    n = len(_creates())
    assert watchdog.main() == 2
    assert len(_creates()) == n


def main():
    home = Path(tempfile.mkdtemp(prefix="alert-offline-"))
    os.environ["BTC_TREND_HOME"] = str(home)
    os.environ["GITHUB_ACTIONS"] = "true"
    os.environ["GITHUB_TOKEN"] = "test-token"
    os.environ["GITHUB_REPOSITORY"] = "o/r"
    os.environ.pop("BTC_TREND_NO_ISSUE", None)
    os.environ.pop("ALERT_WEBHOOK_URL", None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    os.environ["GITHUB_API"] = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        test_late_bar(home)
        test_watchdog(home)
    finally:
        server.shutdown()
    print("test_alert_offline ok")


if __name__ == "__main__":
    main()
