#!/usr/bin/env python3
"""担当の付け外し。GitHub には接続しない。"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ASSIGNEE = "hondatakumi9811-beep"
EVENTS = []
ISSUE = {
    "number": 7,
    "html_url": "http://example.test/issues/7",
    "title": "[ERROR] btc-trend: TEST: 通知経路の発火テスト",
    "comments_url": "http://example.test/issues/7/comments",
    "assignees": [],
}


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
            self._send(200, [ISSUE] if ISSUE["assignees"] else [])
            return
        self._send(404, {})

    def do_POST(self):
        body = self._read()
        parsed = urlparse(self.path)
        EVENTS.append(("POST", parsed.path, body))
        if parsed.path.endswith("/issues") and not parsed.path.endswith("/assignees"):
            ISSUE["assignees"] = [{"login": ASSIGNEE}]
            self._send(201, ISSUE)
            return
        if parsed.path.endswith("/assignees"):
            ISSUE["assignees"] = [{"login": ASSIGNEE}]
            self._send(200, ISSUE)
            return
        if parsed.path.endswith("/comments"):
            self._send(201, {"id": 1})
            return
        self._send(201, {})

    def do_DELETE(self):
        body = self._read()
        EVENTS.append(("DELETE", urlparse(self.path).path, body))
        ISSUE["assignees"] = []
        self._send(200, ISSUE)

    def log_message(self, fmt, *args):
        return


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    ISSUE["comments_url"] = f"http://127.0.0.1:{port}/repos/o/r/issues/7/comments"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    home = Path(tempfile.mkdtemp(prefix="notify-assign-"))
    os.environ["BTC_TREND_HOME"] = str(home)
    os.environ["GITHUB_API"] = f"http://127.0.0.1:{port}"
    os.environ["GITHUB_ACTIONS"] = "true"
    os.environ["GITHUB_TOKEN"] = "test-token"
    os.environ["GITHUB_REPOSITORY"] = "o/r"
    os.environ.pop("BTC_TREND_NO_ISSUE", None)
    os.environ.pop("ALERT_WEBHOOK_URL", None)
    from notify import alert
    alert("ERROR", "TEST: 通知経路の発火テスト", "一回目")
    created = [e for e in EVENTS if e[0] == "POST" and e[1] == "/repos/o/r/issues"]
    assert created and created[0][2]["assignees"] == [ASSIGNEE]
    assert "alert" in created[0][2]["labels"]
    alert("ERROR", "TEST: 通知経路の発火テスト", "二回目")
    deleted = [e for e in EVENTS if e[0] == "DELETE" and e[1].endswith("/assignees")]
    posted = [e for e in EVENTS if e[0] == "POST" and e[1].endswith("/assignees")]
    assert deleted and deleted[0][2]["assignees"] == [ASSIGNEE]
    assert posted and posted[-1][2]["assignees"] == [ASSIGNEE]
    server.shutdown()
    print("test_notify_assign ok")


if __name__ == "__main__":
    main()
