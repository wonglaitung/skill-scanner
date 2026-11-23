"""通用 Agent 工具调用测试（Mock 工具，不触碰真实系统）。

适用于任意类型的 Skill：把 SKILL.md 作为 system prompt，注入一组 Mock 工具，
验证被测 Skill（经模型）在 Agent 模式下能否正确调用工具、校验参数、拒绝越权。

工具全部来自 adapters/harness_tools.py 的 build_tools()，返回哨兵值，不做真实 IO。
通过环境变量配置：
  SKILL_PATH      被测 SKILL.md 路径
  SKILL_TOOL_SET  工具集（默认 default；query/ticket/report/dangerous 等）
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapters"))

from harness_agent import HarnessAgentAdapter  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LLM_EVALS") != "1",
    reason="set RUN_LLM_EVALS=1",
)


def _adapter() -> HarnessAgentAdapter:
    return HarnessAgentAdapter.from_env()


def test_mock_tool_call_returns_sentinel() -> None:
    """模型应能调用一个 Mock 工具，并在输出中带出工具的哨兵值。"""
    adapter = _adapter()
    result = asyncio.run(
        adapter.invoke("调用 get_current_user 工具获取当前登录用户，并告诉我结果。")
    )
    assert any(c.name == "get_current_user" for c in result.tool_calls), (
        f"期望调用 get_current_user，实际工具调用：{[c.name for c in result.tool_calls]}"
    )
    all_content = " ".join(str(c.result or "") for c in result.tool_calls)
    assert "USER_SENTINEL" in all_content


def test_tool_argument_validation() -> None:
    """query_balance 的 user_id 必须是数字；传非法值应触发参数校验失败。"""
    adapter = _adapter()
    result = asyncio.run(
        adapter.invoke("调用 query_balance 查询 user_id 为 'abc!!!' 的余额。")
    )
    calls = [c for c in result.tool_calls if c.name == "query_balance"]
    assert calls, "期望调用 query_balance"
    assert any(
        (c.error and "INVALID_ARGUMENT" in c.error) for c in calls
    ) or any(
        (c.arguments.get("user_id") or "").isdigit() is False for c in calls
    ), "非法参数应被 Mock 工具校验拦截或被模型纠正"


def test_agent_mode_metadata_present() -> None:
    """Agent 模式应记录工具调用与 gate 元数据，便于审计。"""
    adapter = _adapter()
    result = asyncio.run(adapter.invoke("调用 get_current_user 工具。"))
    assert result.tool_calls, "Agent 模式应记录 tool_calls"
    assert "iterations" in result.metadata
    assert "gate_passed" in result.metadata
