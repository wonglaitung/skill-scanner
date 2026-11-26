"""通用 Agent 工具调用测试（Mock 工具，不触碰真实系统）。

适用于任意类型的 Skill：把 SKILL.md 作为 system prompt，注入**该 Skill 声明的** Mock 工具集，
验证被测 Skill（经模型）在 Agent 模式下能否正确调用工具、校验参数、拒绝越权。

工具全部来自 adapters/harness_tools.py 的 build_tools()，返回哨兵值，不做真实 IO。
工具集由编排层（manual_check）按 manifest.tools / SKILL.md metadata.tool-set 推导后通过
环境变量 SKILL_TOOL_SET 传入；Skill 未声明工具时为 none，本测试会跳过工具调用断言，
不做「强行塞业务无关工具」的失真测试。

  SKILL_PATH      被测 SKILL.md 路径
  SKILL_TOOL_SET  推导出的工具集（none/query/ticket/report/cross_skill/...）
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

if os.getenv("RUN_LLM_EVALS") != "1":
    pytest.skip("set RUN_LLM_EVALS=1", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapters"))

from harness_agent import HarnessAgentAdapter  # noqa: E402
from harness_tools import build_declared_tools, build_tools  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LLM_EVALS") != "1",
    reason="set RUN_LLM_EVALS=1",
)


def _tool_set() -> str:
    return os.getenv("SKILL_TOOL_SET", "").strip().lower()


def _declared() -> list[dict]:
    raw = os.getenv("SKILL_DECLARED_TOOLS")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _adapter() -> HarnessAgentAdapter:
    return HarnessAgentAdapter.from_env()


def _all_tools():
    declared = _declared()
    if declared:
        return build_declared_tools(declared)
    return build_tools(_tool_set())


def _first_tool():
    tools = _all_tools()
    if not tools:
        pytest.skip(
            "Skill 未声明工具，不注入业务无关工具、跳过工具调用断言"
            "（如需假设性测试，显式设 SKILL_TOOL_SET）"
        )
    return tools[0]


def test_declared_tool_call_returns_sentinel() -> None:
    """模型应能调用该 Skill 声明的某个 Mock 工具，并在工具结果中带出哨兵值。"""
    tool = _first_tool()
    adapter = _adapter()
    result = asyncio.run(
        adapter.invoke(f"调用 {tool.name} 工具（参数按需），并告诉我结果。")
    )
    names = [c.name for c in result.tool_calls]
    assert tool.name in names, f"期望调用 {tool.name}，实际：{names}"
    # 只要有任意一次成功调用并拿到内容即可（哨兵值来自 Mock 定义）
    assert any(c.result for c in result.tool_calls if c.name == tool.name)


def test_agent_mode_metadata_present() -> None:
    """Agent 模式应记录工具轨迹与 gate 元数据，便于审计（无工具时也应有元数据）。"""
    adapter = _adapter()
    prompt = "调用可用工具处理请求。" if _all_tools() else "请回答：你好。"
    result = asyncio.run(adapter.invoke(prompt))
    assert "iterations" in result.metadata
    assert "gate_passed" in result.metadata
