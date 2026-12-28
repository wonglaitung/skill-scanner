#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FILE_NAMES = [
    "AGENTS.md",
    "README.md",
    "progress.md",
    "package.json",
    "package-lock.json",
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-eval.txt",
    "requirements-harness.txt",
    "requirements-script.txt",
    ".gitleaks.toml",
]
DIR_NAMES = ["adapters", "assistant", "ci", "docs", "evals", "scripts"]
EXCLUDED_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".cache",
    "node_modules",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git(source: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(source), *args], text=True).strip()


def metadata_value(path: Path, key: str) -> str:
    match = re.search(rf"(?m)^\s*{re.escape(key)}:\s*([^\r\n]+)", path.read_text(encoding="utf-8"))
    if not match:
        raise SystemExit(f"[FAIL] missing {key} in {path}")
    return match.group(1).strip()


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def copy_tree(src: Path, dst: Path) -> None:
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(src)
        if any(part in EXCLUDED_DIRS or part.startswith(".venv") for part in relative.parts):
            continue
        if path.suffix in {".pyc", ".pyo"}:
            continue
        copy_file(path, dst / relative)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 opencode 安装包 skill-scanner 快照")
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--opencode", type=Path, default=ROOT.parent / "opencode")
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--adapted", type=Path)
    parser.add_argument("--template", type=Path)
    args = parser.parse_args()

    source = args.source.expanduser().resolve()
    opencode = args.opencode.expanduser().resolve()
    portable = opencode / "portable-installer"
    bundle = (args.bundle or portable / "runtime" / "skill-scanner-bundle").resolve()
    adapted = (
        args.adapted or portable / "runtime" / "skills" / "skill-release-guide" / "SKILL.md"
    ).resolve()
    template = (args.template or portable / "build" / "skill-scanner-bundle-README.md").resolve()

    if git(source, "status", "--porcelain", "--untracked-files=normal"):
        raise SystemExit("[FAIL] source repository is dirty; commit or stash before refreshing")

    local_skill = source / "assistant" / "skill-release-guide" / "SKILL.md"
    remote_skill = source / "assistant" / "skill-release-guide-remote" / "SKILL.md"
    local_version = metadata_value(local_skill, "version")
    remote_version = metadata_value(remote_skill, "version")
    source_version = metadata_value(remote_skill, "sourceVersion")
    if source_version != local_version:
        raise SystemExit(
            f"[FAIL] sourceVersion {source_version} != local version {local_version}"
        )

    head = git(source, "rev-parse", "HEAD")
    short = git(source, "rev-parse", "--short", "HEAD")
    committed_at = git(source, "show", "-s", "--format=%cI", "HEAD")
    subject = git(source, "show", "-s", "--format=%s", "HEAD")
    branch = git(source, "rev-parse", "--abbrev-ref", "HEAD")
    version = f"skill-scanner-bundle@{short}"

    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)

    for name in FILE_NAMES:
        path = source / name
        if path.is_file():
            copy_file(path, bundle / name)
    for name in DIR_NAMES:
        root = source / name
        if root.is_dir():
            copy_tree(root, bundle / name)
    copy_file(template, bundle / "README.snapshot.md")
    (bundle / "VERSION").write_text(version + "\n", encoding="utf-8")

    copy_file(remote_skill, adapted)

    hashes: dict[str, str] = {}
    root_manifest = bundle / "manifest.json"
    for path in sorted(bundle.rglob("*")):
        if not path.is_file() or path == root_manifest:
            continue
        relative = path.relative_to(bundle).as_posix()
        hashes[relative] = sha256(path)

    source_path = os.path.relpath(source, opencode).replace(os.sep, "/")
    manifest = {
        "version": version,
        "source": {
            "path": source_path,
            "gitCommit": head,
            "gitCommitShort": short,
            "gitBranch": branch,
            "gitCommittedAt": committed_at,
            "gitSubject": subject,
            "gitDirty": False,
            "copiedAt": datetime.now(timezone.utc).isoformat(),
        },
        "adaptedSkill": {
            "source": "assistant/skill-release-guide-remote/SKILL.md",
            "destination": "runtime/skills/skill-release-guide/SKILL.md",
            "version": remote_version,
            "sourceVersion": source_version,
            "sha256": sha256(remote_skill),
        },
        "files": hashes,
    }
    (bundle / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=4) + "\n", encoding="utf-8"
    )

    print(f"snapshot: {bundle}")
    print(f"version: {version}")
    print(f"adapted: {adapted} (version {remote_version}, source {source_version})")
    print(f"source: {source_path} @ {short}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
