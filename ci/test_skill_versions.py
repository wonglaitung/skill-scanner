from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "skill_versions.py"


def _seed(root: Path, local: str, remote: str, source: str) -> None:
    local_dir = root / "assistant" / "skill-release-guide"
    remote_dir = root / "assistant" / "skill-release-guide-remote"
    local_dir.mkdir(parents=True)
    remote_dir.mkdir(parents=True)
    (local_dir / "SKILL.md").write_text(f"---\n  version: {local}\n---\n", encoding="utf-8")
    (remote_dir / "SKILL.md").write_text(
        f"---\n  version: {remote}\n  sourceVersion: {source}\n---\n", encoding="utf-8"
    )
    (root / "assistant" / "README.md").write_text(
        f"当前本地版 `{local}`，远端版 `{remote}`（`sourceVersion: {source}`）。",
        encoding="utf-8",
    )


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *args],
        text=True,
        capture_output=True,
        timeout=30,
    )


def _field(path: Path, key: str) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(f"{key}:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError(f"missing {key} in {path}")


def test_check_fails_on_mismatch_then_sync_and_bump(tmp_path: Path) -> None:
    _seed(tmp_path, "1.2.3", "2.0.0", "1.2.2")
    assert _run(tmp_path, "--check").returncode == 1

    assert _run(tmp_path, "--sync").returncode == 0
    remote = tmp_path / "assistant" / "skill-release-guide-remote" / "SKILL.md"
    assert _field(remote, "sourceVersion") == "1.2.3"
    assert _field(remote, "version") == "2.0.0"
    assert _run(tmp_path, "--check").returncode == 0

    assert _run(tmp_path, "--bump").returncode == 0
    local = tmp_path / "assistant" / "skill-release-guide" / "SKILL.md"
    assert _field(local, "version") == "1.2.4"
    assert _field(remote, "version") == "2.0.1"
    assert _field(remote, "sourceVersion") == "1.2.4"
    assert "1.2.4" in (tmp_path / "assistant" / "README.md").read_text(encoding="utf-8")
