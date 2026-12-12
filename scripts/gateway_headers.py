from __future__ import annotations

import os
import uuid

_PROCESS_SESSION = "ses_" + uuid.uuid4().hex + uuid.uuid4().hex


def _session_id() -> str:
    return os.getenv("SKILL_SESSION") or os.getenv("OPENCODE_SESSION") or _PROCESS_SESSION


def _request_id() -> str:
    return (
        os.getenv("SKILL_REQUEST")
        or os.getenv("OPENCODE_REQUEST")
        or "msg_" + uuid.uuid4().hex
    )


def _user_agent() -> str:
    explicit = os.getenv("SKILL_USER_AGENT") or os.getenv("OPENCODE_USER_AGENT")
    if explicit:
        return explicit
    version = os.getenv("SKILL_OPENCODE_VERSION") or os.getenv("OPENCODE_VERSION")
    return f"opencode/{version}" if version else "opencode/1.19.5"


def opencode_headers() -> dict[str, str]:
    session = _session_id()
    headers = {
        "User-Agent": _user_agent(),
        "x-opencode-session-id": session,
        "x-opencode-session": session,
        "x-opencode-request": _request_id(),
        "x-opencode-client": os.getenv("SKILL_CLIENT")
        or os.getenv("OPENCODE_CLIENT")
        or "cli",
    }
    project = os.getenv("SKILL_PROJECT") or os.getenv("OPENCODE_PROJECT")
    if project:
        headers["x-opencode-project"] = project
    parent = os.getenv("SKILL_PARENT_SESSION") or os.getenv("OPENCODE_PARENT_SESSION")
    if parent:
        headers["x-opencode-parent-session-id"] = parent
    return headers
