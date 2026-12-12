#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_SKILL = "assistant/skill-release-guide/SKILL.md"
REMOTE_SKILL = "assistant/skill-release-guide-remote/SKILL.md"
ASSISTANT_README = "assistant/README.md"

VERSION_RE = re.compile(r"(?m)^(  version:\s*)(\d+\.\d+\.\d+)\s*$")
SOURCE_RE = re.compile(r"(?m)^(  sourceVersion:\s*)(\d+\.\d+\.\d+)\s*$")
README_RE = re.compile(
    r"当前本地版 `\d+\.\d+\.\d+`，远端版 `\d+\.\d+\.\d+`（`sourceVersion: \d+\.\d+\.\d+`）"
)


def read_field(path: Path, pattern: re.Pattern[str], label: str) -> str:
    match = pattern.search(path.read_text(encoding="utf-8"))
    if not match:
        raise SystemExit(f"[FAIL] missing {label} in {path}")
    return match.group(2)


def write_field(path: Path, pattern: re.Pattern[str], label: str, value: str) -> None:
    text = path.read_text(encoding="utf-8")
    new, count = pattern.subn(lambda match: match.group(1) + value, text, count=1)
    if count != 1:
        raise SystemExit(f"[FAIL] cannot update {label} in {path}")
    path.write_text(new, encoding="utf-8")


def bump(value: str) -> str:
    major, minor, patch = (int(part) for part in value.split("."))
    return f"{major}.{minor}.{patch + 1}"


def sync_readme(root: Path, local: str, remote: str) -> None:
    path = root / ASSISTANT_README
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    replacement = (
        f"当前本地版 `{local}`，远端版 `{remote}`（`sourceVersion: {local}`）"
    )
    new = README_RE.sub(replacement, text, count=1)
    if new != text:
        path.write_text(new, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="校验/同步入口技能版本")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="校验 sourceVersion == 本地 version")
    group.add_argument("--sync", action="store_true", help="把远端 sourceVersion 同步为本地 version")
    group.add_argument("--bump", action="store_true", help="本地与远端 patch 各 +1，并同步 sourceVersion")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()

    root = args.root.expanduser().resolve()
    local_path = root / LOCAL_SKILL
    remote_path = root / REMOTE_SKILL
    local = read_field(local_path, VERSION_RE, "local version")
    remote = read_field(remote_path, VERSION_RE, "remote version")
    source = read_field(remote_path, SOURCE_RE, "remote sourceVersion")

    if args.check:
        if source != local:
            print(
                f"[FAIL] sourceVersion {source} != local version {local}；"
                "运行 python scripts/skill_versions.py --sync"
            )
            return 1
        print(f"[OK] local {local} == remote sourceVersion {source} (remote {remote})")
        return 0

    if args.bump:
        local = bump(local)
        remote = bump(remote)
        write_field(local_path, VERSION_RE, "local version", local)
        write_field(remote_path, VERSION_RE, "remote version", remote)
    write_field(remote_path, SOURCE_RE, "remote sourceVersion", local)
    sync_readme(root, local, remote)
    print(f"[OK] local {local}, remote {remote}, sourceVersion {local}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
