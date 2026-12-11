from __future__ import annotations

import os


def opencode_headers() -> dict[str, str]:
    session = os.getenv("SKILL_SESSION") or f"skill-check-{os.getpid()}"
    return {
        "User-Agent": os.getenv("SKILL_USER_AGENT") or "opencode/skill-check",
        "x-opencode-session": session,
        "x-opencode-request": os.getenv("SKILL_REQUEST") or session,
        "x-opencode-client": os.getenv("SKILL_CLIENT") or "eval",
        "x-opencode-project": os.getenv("SKILL_PROJECT") or "eval-project",
    }
