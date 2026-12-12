from __future__ import annotations

from pathlib import Path

import yaml


class FrontmatterError(ValueError):
    pass


def split_frontmatter(text: str) -> tuple[dict, str]:
    """解析 SKILL.md 的 YAML frontmatter，返回 (frontmatter, body)。"""
    if not text.startswith("---"):
        raise FrontmatterError("SKILL.md must start with YAML frontmatter")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise FrontmatterError("SKILL.md frontmatter is not terminated")
    data = yaml.safe_load(parts[1]) or {}
    if not isinstance(data, dict):
        raise FrontmatterError("frontmatter must be a YAML mapping")
    return data, parts[2]


def parse_frontmatter_text(text: str) -> dict:
    return split_frontmatter(text)[0]


def parse_frontmatter(path: Path) -> dict:
    return parse_frontmatter_text(path.read_text(encoding="utf-8"))
