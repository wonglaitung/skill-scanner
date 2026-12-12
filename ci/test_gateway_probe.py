from __future__ import annotations

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts" / "preflight.py")
preflight = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(preflight)


def serve(status: int) -> tuple[ThreadingHTTPServer, dict]:
    captured: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            captured.update(
                {
                    "method": self.command,
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "user_agent": self.headers.get("User-Agent"),
                    "session": self.headers.get("x-opencode-session"),
                    "session_id": self.headers.get("x-opencode-session-id"),
                    "request": self.headers.get("x-opencode-request"),
                    "client": self.headers.get("x-opencode-client"),
                    "project": self.headers.get("x-opencode-project"),
                    "body": json.loads(raw or b"{}"),
                }
            )
            payload = json.dumps({"code": status}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, captured


def call(server: ThreadingHTTPServer, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    for key in (
        "SKILL_REQUEST",
        "SKILL_CLIENT",
        "SKILL_PROJECT",
        "SKILL_USER_AGENT",
        "SKILL_PARENT_SESSION",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SKILL_SESSION", "skill-check-test")
    try:
        return preflight.check_gateway(
            f"http://127.0.0.1:{server.server_port}/v1",
            "test-key",
            "test-model",
        )
    finally:
        server.shutdown()
        server.server_close()


def test_gateway_probe_posts_chat_completions(monkeypatch: pytest.MonkeyPatch) -> None:
    server, captured = serve(200)
    status, message = call(server, monkeypatch)
    assert status == "OK", message
    assert captured["method"] == "POST"
    assert captured["path"] == "/v1/chat/completions"
    assert captured["authorization"] == "Bearer test-key"
    assert captured["user_agent"] == "opencode/1.19.5"
    assert captured["session"] == "skill-check-test"
    assert captured["session_id"] == "skill-check-test"
    assert captured["request"].startswith("msg_")
    assert captured["client"] == "cli"
    assert captured["project"] is None
    assert captured["body"]["model"] == "test-model"
    assert captured["body"]["max_tokens"] == 1


@pytest.mark.parametrize(
    ("status", "expected", "expected_message"),
    [
        (401, "FAIL", "SKILL_API_KEY"),
        (403, "FAIL", "未放行"),
        (429, "WARN", "限流"),
        (400, "FAIL", "SKILL_MODEL"),
        (500, "FAIL", "HTTP 500"),
    ],
)
def test_gateway_probe_classifies_status(
    status: int, expected: str, expected_message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, _ = serve(status)
    actual, message = call(server, monkeypatch)
    assert actual == expected, message
    assert expected_message in message
