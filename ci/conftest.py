"""pytest 全局跳过规则：跳过依赖特定目标包的测试。

targets/ 由 init 在本地生成、不入库；干净 checkout（如 CI）没有它，
本地也可能只有部分目标包。这些测试应在对应 Skill 不存在时跳过而非失败，
否则 CI/本地会因缺少目标包而报错。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TARGETS_DIR = ROOT / "targets"

# (测试文件, 测试函数) -> 所需的 Skill 目录名
NEEDS_SKILL = {
    ("test_preflight.py", "test_infer_kind"): "md-to-word",
    ("test_scan_all.py", "test_scan_all_preflight"): "write-report",
    ("test_target_preflight.py", "test_target_preflight_prompt"): "write-report",
    ("test_target_preflight.py", "test_target_preflight_tool"): "account-balance-query",
    ("test_validate_skill.py", "test_example_skill_is_valid"): "expense-policy-qa",
}


def pytest_collection_modifyitems(config, items: list[pytest.Item]) -> None:
    for item in items:
        key = (Path(str(item.fspath)).name, item.name)
        skill = NEEDS_SKILL.get(key)
        if skill is None:
            continue
        if not (TARGETS_DIR / skill / "SKILL.md").exists():
            item.add_marker(
                pytest.mark.skip(
                    reason=f"目标包 targets/{skill} 未生成，跳过依赖它的测试"
                )
            )
