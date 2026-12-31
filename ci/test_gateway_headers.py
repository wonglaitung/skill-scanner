from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from gateway_headers import opencode_headers  # noqa: E402

_ALL_ENV = [
    "SKILL_SESSION",
    "OPENCODE_SESSION",
    "SKILL_REQUEST",
    "OPENCODE_REQUEST",
    "SKILL_CLIENT",
    "OPENCODE_CLIENT",
    "SKILL_PROJECT",
    "OPENCODE_PROJECT",
    "SKILL_USER_AGENT",
    "OPENCODE_USER_AGENT",
    "SKILL_OPENCODE_VERSION",
    "OPENCODE_VERSION",
    "SKILL_PARENT_SESSION",
    "OPENCODE_PARENT_SESSION",
]


def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ALL_ENV:
        monkeypatch.delenv(key, raising=False)


def test_default_headers_match_opencode(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    headers = opencode_headers()
    assert headers["User-Agent"] == "opencode/1.19.5"
    assert headers["x-opencode-client"] == "cli"
    assert headers["x-opencode-session-id"] == headers["x-opencode-session"]
    assert headers["x-opencode-session"].startswith("ses_")
    assert headers["x-opencode-request"].startswith("msg_")
    assert "x-opencode-project" not in headers
    assert "x-opencode-parent-session-id" not in headers


def test_env_overrides_and_unique_request(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("SKILL_SESSION", "ses_custom")
    monkeypatch.setenv("SKILL_REQUEST", "msg_custom")
    monkeypatch.setenv("SKILL_CLIENT", "cli")
    monkeypatch.setenv("SKILL_PROJECT", "proj_123")
    monkeypatch.setenv("SKILL_PARENT_SESSION", "ses_parent")
    monkeypatch.setenv("SKILL_USER_AGENT", "opencode/9.9.9")
    headers = opencode_headers()
    assert headers["User-Agent"] == "opencode/9.9.9"
    assert headers["x-opencode-session"] == "ses_custom"
    assert headers["x-opencode-request"] == "msg_custom"
    assert headers["x-opencode-project"] == "proj_123"
    assert headers["x-opencode-parent-session-id"] == "ses_parent"

    monkeypatch.delenv("SKILL_REQUEST")
    first = opencode_headers()["x-opencode-request"]
    second = opencode_headers()["x-opencode-request"]
    assert first.startswith("msg_")
    assert first != second


def test_internal_gateway_call_sites_include_session_headers() -> None:
    required = (
        "User-Agent",
        "x-opencode-session-id",
        "x-opencode-session",
        "x-opencode-request",
        "x-opencode-client",
    )
    for rel in (
        "scripts/scaffold_target.py",
        "scripts/prompt_audit.py",
        "scripts/preflight.py",
        "scripts/judge_calibration.py",
        "adapters/skill_adapter.py",
        "adapters/harness_agent.py",
        "assistant/skill-release-guide/SKILL.md",
        "docs/Agent Skill 工程化检查方案与生产路线.md",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "opencode_headers" in text, rel
    rest = (ROOT / "evals/garak/rest_config.json").read_text(encoding="utf-8")
    for key in required:
        assert key in rest
    assert "Authorization" in rest
