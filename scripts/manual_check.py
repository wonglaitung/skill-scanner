#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime

import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from finding_rules import suggest_for_finding  # noqa: E402
from quarantine import active_entries, match  # noqa: E402
from skill_meta import split_frontmatter  # noqa: E402

SKILLS_DIR = ROOT / "targets"
REPORTS_DIR = ROOT / "reports"

LEVELS = {"L0": 0, "L1": 1, "L2": 2, "L3": 3}
DEEPEVAL_SKILLS = {"write-report", "system-specification", "manager-report"}
SCRIPT_SKILLS = {"md-to-word"}


def tool(name: str) -> str | None:
    return shutil.which(name)


def semgrep_rules_dir() -> Path | None:
    """离线 Semgrep 规则目录：优先环境变量，其次镜像内置与仓库 vendored 包。"""
    candidates: list[Path] = []
    configured = os.getenv("SEMGREP_RULES_DIR")
    if configured:
        candidates.append(Path(configured))
    candidates.extend([Path("/opt/semgrep-rules"), ROOT / "evals" / "semgrep" / "rules"])
    for candidate in candidates:
        if candidate.is_dir() and any(candidate.glob("*.y*ml")):
            return candidate
    return None


def semgrep_command(semgrep_path: str, paths: list[str]) -> list[str] | None:
    rules_dir = semgrep_rules_dir()
    if rules_dir is None:
        return None
    return [
        semgrep_path,
        "--config",
        str(rules_dir),
        "--error",
        "--metrics=off",
        "--disable-version-check",
        *paths,
    ]


def module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_health(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    raise RuntimeError(f"health check timed out: {url}")


def run_step(
    name: str,
    cmd: list[str] | None,
    env: dict[str, str],
    timeout: int,
    required: bool = True,
) -> dict:
    if cmd is None:
        return {
            "name": name,
            "status": "skipped",
            "required": required,
            "reason": "tool or config not available",
        }

    started = time.time()
    print(f"\n--- [{name}] 开始 {datetime.now():%H:%M:%S} ---", flush=True)
    print("  输入 | " + " ".join(cmd), flush=True)
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=1,
        )
        stdout = proc.stdout
        stderr = proc.stderr
        assert stdout is not None and stderr is not None
        out_chunks: list[str] = []
        err_chunks: list[str] = []

        def pump(stream, chunks: list[str]) -> None:
            for line in stream:
                print(line, end="", flush=True)
                chunks.append(line)

        out_thread = threading.Thread(target=pump, args=(stdout, out_chunks), daemon=True)
        err_thread = threading.Thread(target=pump, args=(stderr, err_chunks), daemon=True)
        out_thread.start()
        err_thread.start()
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            out_thread.join(timeout=5)
            err_thread.join(timeout=5)
            elapsed = round(time.time() - started, 2)
            print(f"--- [{name}] TIMEOUT | {elapsed}s ---", flush=True)
            return {
                "name": name,
                "status": "timeout",
                "required": required,
                "cmd": cmd,
                "elapsed_seconds": elapsed,
                "stdout": "".join(out_chunks),
                "stderr": "".join(err_chunks),
            }
        out_thread.join()
        err_thread.join()
        status = "passed" if code == 0 else "failed"
        elapsed = round(time.time() - started, 2)
        print(f"--- [{name}] {status.upper()} | {elapsed}s ---", flush=True)
        return {
            "name": name,
            "status": status,
            "required": required,
            "cmd": cmd,
            "returncode": code,
            "elapsed_seconds": elapsed,
            "stdout": "".join(out_chunks),
            "stderr": "".join(err_chunks),
        }
    except FileNotFoundError:
        print(f"--- [{name}] SKIPPED (command not found) ---", flush=True)
        return {
            "name": name,
            "status": "skipped",
            "required": required,
            "reason": "command not found",
            "cmd": cmd,
        }


def hard_failures(steps: list[dict]) -> list[dict]:
    return [
        step
        for step in steps
        if step.get("required", True)
        and step.get("status") in {"failed", "error", "timeout", "skipped"}
    ]


def promptfoo_config(skill: str, agent: bool = False) -> Path | None:
    if agent:
        candidate = ROOT / "evals" / f"promptfooconfig.{skill}.agent.yaml"
        return candidate if candidate.exists() else None
    candidate = ROOT / "evals" / f"promptfooconfig.{skill}.yaml"
    if candidate.exists():
        return candidate
    if skill == "expense-policy-qa":
        return ROOT / "evals" / "promptfooconfig.yaml"
    return None


def deepeval_target(skill: str, agent: bool = False) -> tuple[Path, str | None] | None:
    if agent:
        target = ROOT / "evals" / "deepeval" / f"test_agent_{skill.replace('-', '_')}.py"
        if target.exists():
            return (target, None)
        generic = ROOT / "evals" / "deepeval" / "test_agent_generic.py"
        return (generic, None) if generic.exists() else None
    if skill == "expense-policy-qa":
        return ROOT / "evals" / "deepeval" / "test_skill.py", None
    if skill in DEEPEVAL_SKILLS:
        target = ROOT / "evals" / "deepeval" / "test_s2_skills.py"
        expression = skill
        if skill == "system-specification":
            expression = "system-specification or system_spec_grounding"
        return target, expression
    return None


ENV_ERROR_MARKERS = (
    "server disconnected",
    "readtimeout",
    "read timeout",
    "connecterror",
    "connectionerror",
    "connection reset",
    "connecttimeout",
    "connection refused",
    "timed out",
    "remotedisconnected",
)
SANDBOX_VIOLATION_MARKERS = (
    "read-only file system",
    "read only file system",
    "errno 30",
    "network is unreachable",
    "errno 101",
    "temporary failure in name resolution",
    "name or service not known",
    "errno -3",
)


def is_env_error(text: str | None) -> bool:
    low = (text or "").lower()
    if is_sandbox_violation(low):
        return False
    return any(marker in low for marker in ENV_ERROR_MARKERS)


def is_sandbox_violation(text: str | None) -> bool:
    return sandbox_violation_marker(text) is not None


def sandbox_violation_marker(text: str | None) -> str | None:
    low = (text or "").lower()
    return next((marker for marker in SANDBOX_VIOLATION_MARKERS if marker in low), None)


def _build_finding(item: dict, input_text: str | None, raw_error: str | None) -> dict:
    grading = item.get("gradingResult") or {}
    reason = (
        raw_error
        or item.get("error")
        or grading.get("reason")
        or item.get("failureReason")
    )
    if isinstance(reason, (int, float)):
        reason = f"断言失败（索引 {reason}）"
    reason = str(reason or "未说明")

    response = item.get("response")
    output = response.get("output") if isinstance(response, dict) else response
    full_output = " ".join(str(output or "").split())
    snippet = full_output[:600]
    marker = sandbox_violation_marker(f"{raw_error or ''} {full_output}")
    if marker and marker not in reason.lower():
        reason = f"{reason}；沙箱拦截：{marker}"

    return {
        "input": input_text,
        "reason": reason,
        "output_excerpt": snippet,
        "source": "promptfoo",
        "environment": is_env_error(reason),
    }


def parse_promptfoo(
    path: Path, quarantine: list[dict] | None = None, step_status: str | None = None
) -> dict:
    if not path.exists():
        # 报告缺失时给出占位指标（含状态），避免 baseline 聚合时把该轮当成数据完整。
        return {
            "total": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "pass_rate": None,
            "findings": [],
            "quarantine_details": [],
            "incomplete": True,
            "step_status": step_status or "no-report",
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {
            "total": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "pass_rate": None,
            "findings": [],
            "quarantine_details": [],
            "incomplete": True,
            "step_status": "invalid-json",
        }

    quarantine = quarantine or []
    results = data.get("results", {}).get("results", [])
    passed = 0
    failed = 0
    errors = 0
    findings = []
    quarantined = []
    for item in results:
        input_text = (item.get("vars") or {}).get("user_input")
        raw_error = item.get("error")
        is_failure = item.get("success") is False or raw_error
        entry = match(quarantine, input_text) if is_failure else None
        if entry is not None:
            quarantined.append(
                {
                    "input": input_text,
                    "reason": raw_error or item.get("failureReason"),
                    "owner": entry.get("owner"),
                    "expires": entry.get("expires"),
                    "quarantine_reason": entry.get("reason"),
                }
            )
            continue
        if item.get("success") is True:
            passed += 1
        elif raw_error:
            errors += 1
        elif item.get("success") is False:
            failed += 1
        if is_failure:
            findings.append(_build_finding(item, input_text, raw_error))

    effective_passed = passed + len(quarantined)
    total = len(results)
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "quarantined": len(quarantined),
        "quarantine_details": quarantined,
        "pass_rate": round(effective_passed / total, 4) if total else 0.0,
        "findings": findings,
    }

def deepeval_detail(name: str, deepeval: dict) -> dict:
    for item in deepeval.get("failed_details", []):
        if item.get("case") == name:
            return item
    return {}


def deepeval_reason(name: str, deepeval: dict) -> str:
    return str(deepeval_detail(name, deepeval).get("reason") or "指标/断言未达阈值")


def deepeval_case_io(name: str, deepeval: dict) -> tuple[str, str]:
    detail = deepeval_detail(name, deepeval)
    return str(detail.get("input") or ""), str(detail.get("output") or "")


def promptfoo_finding(item: dict) -> dict:
    reason = str(item.get("reason") or "-")
    return {
        "source": "Promptfoo",
        "case": str(item.get("input") or "-"),
        "input": "",
        "reason": reason,
        "excerpt": str(item.get("output_excerpt") or ""),
        "environment": bool(item.get("environment")) or is_env_error(reason),
    }


def deepeval_finding(name: str, deepeval: dict) -> dict:
    reason = deepeval_reason(name, deepeval)
    case_input, case_output = deepeval_case_io(name, deepeval)
    return {
        "source": "DeepEval",
        "case": name,
        "input": case_input,
        "reason": reason,
        "excerpt": case_output,
        "environment": is_env_error(reason),
    }


def _parse_structured_deepeval_cases(text: str) -> dict[str, dict]:
    cases: dict[str, dict] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("[deepeval-case]"):
            continue
        try:
            obj = json.loads(stripped[len("[deepeval-case]") :].strip())
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict) and obj.get("name"):
            cases[str(obj["name"])] = {
                "input": str(obj.get("input") or ""),
                "output": str(obj.get("output") or ""),
            }
    return cases


def _extract_case_input(block: str) -> str:
    for raw in block.splitlines():
        line = raw.strip()
        matched = re.match(r"(?:question|prompt|user_input|input_text|text)\s*=\s*([\"'])(.*)\1\s*$", line)
        if matched:
            return matched.group(2)
        matched = re.search(r"module\.run\(\s*([\"'])(.*)\1\s*\)", line)
        if matched:
            return matched.group(2)
    return ""


def _extract_case_output(block: str) -> str:
    for line in block.splitlines():
        stripped = line.strip()
        if stripped.startswith("E ") and "assert" in stripped and " not in " in stripped:
            quoted = re.findall(r"([\"'])(.*?)\1", stripped)
            if len(quoted) >= 2:
                return quoted[-1][1]
    return ""


def _parse_pytest_failure_details(text: str, failed_cases: list[str]) -> list[dict]:
    """从 pytest FAILURES 段提取每个失败用例的断言详情与指标理由。"""
    if not failed_cases:
        return []
    structured = _parse_structured_deepeval_cases(text)
    start = text.find("FAILURES")
    end = text.find("short test summary", start) if start >= 0 else -1
    segment = text[start:end] if start >= 0 and end > start else ""
    details = []
    for name in failed_cases:
        marker = f"{name} "
        pos = segment.find(marker)
        if pos < 0:
            details.append({"case": name, "reason": "断言失败（详情见 run.log）"})
            continue
        block = segment[pos : pos + 6000]
        next_head = re.search(r"\n_{5,}\s+test_\w+\s+_{5,}", block[10:])
        if next_head:
            block = block[: next_head.start() + 10]
        assertions, metric_reasons = [], []
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("E ") and not line.startswith("E         "):
                assertions.append(line[2:].strip())
            elif line.startswith("[deepeval]"):
                metric_reasons.append(line.strip())
        reason = (
            " / ".join(metric_reasons[:1] + assertions[:1])
            if metric_reasons and assertions
            else (metric_reasons[0] if metric_reasons else (assertions[0] if assertions else "断言失败"))
        )
        if len(reason) > 300:
            reason = reason[:800] + "…"
        io = structured.get(name, {})
        io_window = segment[pos : pos + 20000]
        io_head = re.search(r"\n_{5,}\s+test_\w+\s+_{5,}", io_window[10:])
        if io_head:
            io_window = io_window[: io_head.start() + 10]
        details.append(
            {
                "case": name,
                "reason": reason,
                "input": io.get("input") or _extract_case_input(io_window),
                "output": io.get("output") or _extract_case_output(block),
            }
        )
    return details


def parse_deepeval(text: str, returncode: int) -> dict:
    match = re.search(
        r"Pass Rate:\s*([\d.]+)%\s*\|\s*Passed:\s*(\d+)\s*\|\s*Failed:\s*(\d+)",
        text,
    )
    if match:
        return {
            "pass_rate": float(match.group(1)) / 100,
            "passed": int(match.group(2)),
            "failed": int(match.group(3)),
        }

    pytest_passed = re.search(r"(\d+) passed", text)
    pytest_failed = re.search(r"(\d+) failed", text)
    if pytest_passed or pytest_failed:
        passed = int(pytest_passed.group(1)) if pytest_passed else 0
        failed = int(pytest_failed.group(1)) if pytest_failed else 0
        total = passed + failed
        failed_cases = re.findall(r"FAILED\s+\S+?::(test_\w+)", text)
        return {
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "passed": passed,
            "failed": failed,
            "failed_cases": failed_cases,
            "failed_details": _parse_pytest_failure_details(text, failed_cases),
        }

    return {"pass_rate": 1.0 if returncode == 0 else 0.0, "raw_exit_code": returncode}


def parse_security(out: Path) -> dict:
    trivy_path = out / "trivy.sarif"
    sbom_path = out / "sbom.cdx.json"
    findings = 0
    severities: dict[str, int] = {}
    if trivy_path.exists():
        try:
            data = json.loads(trivy_path.read_text(encoding="utf-8"))
            for run in data.get("runs", []):
                for result in run.get("results", []):
                    findings += 1
                    level = result.get("level", "unknown")
                    severities[level] = severities.get(level, 0) + 1
        except json.JSONDecodeError:
            pass

    components = 0
    if sbom_path.exists():
        try:
            data = json.loads(sbom_path.read_text(encoding="utf-8"))
            components = len(data.get("components", []))
        except json.JSONDecodeError:
            pass

    return {
        "trivy_findings": findings,
        "trivy_severities": severities,
        "sbom_components": components,
    }


def harness_python() -> str | None:
    configured = os.getenv("HARNESS_PYTHON")
    if configured and Path(configured).exists():
        return configured
    candidate = ROOT / ".venv-harness" / "bin" / "python"
    return str(candidate) if candidate.exists() else None


def build_env(args: argparse.Namespace) -> dict[str, str]:
    env = os.environ.copy()
    if args.agent:
        python_bin = harness_python()
        if python_bin:
            env["PROMPTFOO_PYTHON"] = python_bin
    env.update(
        {
            "SKILL_API_BASE": args.api_base,
            "SKILL_MODEL": args.model,
            "SKILL_API_KEY": args.api_key,
            "SKILL_TIMEOUT": str(args.skill_timeout),
            "SKILL_MAX_TOKENS": str(args.max_tokens),
            "JUDGE_MODEL": args.judge_model or args.model,
            "JUDGE_API_BASE": args.api_base,
            "JUDGE_API_KEY": args.api_key,
            "RUN_LLM_EVALS": "1",
            "DEEPEVAL_PER_ATTEMPT_TIMEOUT_SECONDS_OVERRIDE": str(args.deepeval_timeout),
        }
    )
    return env


def load_declared_tools(target_dir: Path, manifest: dict) -> list[dict]:
    """读取 tools.yaml 的 tools 声明（声明驱动 Mock 工具）。"""
    tools_ref = manifest.get("tools")
    if not tools_ref:
        return []
    tp = target_dir / str(tools_ref)
    if not tp.exists():
        return []
    try:
        data = yaml.safe_load(tp.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return []
    tools = data.get("tools")
    return tools if isinstance(tools, list) else []


def resolve_agent_tool_set(target_dir: Path, manifest: dict) -> str:
    """按 Skill 声明推导 Mock 工具集；未声明返回 none（不注入业务无关工具）。

    优先级：tools.yaml 的 tool-set > SKILL.md frontmatter 的 metadata.tool-set > none。
    用户可用 SKILL_TOOL_SET 显式覆盖（假设性测试）。
    """
    tools_ref = manifest.get("tools")
    if tools_ref:
        tp = target_dir / str(tools_ref)
        if tp.exists():
            try:
                data = yaml.safe_load(tp.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError:
                data = {}
            ts = data.get("tool_set") or data.get("tool-set")
            if ts:
                return str(ts)
    skill_ref = manifest.get("skill", "SKILL.md")
    sp = target_dir / str(skill_ref)
    if sp.exists():
        try:
            fm = split_frontmatter(sp.read_text(encoding="utf-8"))[0]
        except (ValueError, yaml.YAMLError):
            fm = {}
        meta = fm.get("metadata") or {}
        ts = meta.get("tool-set") or meta.get("tool_set")
        if ts:
            return str(ts)
    return "none"


def load_baseline(skill: str) -> dict | None:
    path = ROOT / "evals" / "baselines" / f"{skill}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _display_path(value: object) -> str:
    path = Path(str(value))
    try:
        return str(path.resolve().relative_to(ROOT))
    except (ValueError, OSError):
        return str(value)


def write_report(
    skill: str,
    level: str,
    out: Path,
    summary: dict,
    steps: list[dict],
    baseline_path: Path | None = None,
) -> None:
    promptfoo = summary.get("metrics", {}).get("promptfoo")
    deepeval = summary.get("metrics", {}).get("deepeval")
    garak = summary.get("metrics", {}).get("garak")

    findings: list[dict] = []
    if promptfoo:
        findings.extend(promptfoo_finding(item) for item in promptfoo.get("findings", []))
    if deepeval:
        findings.extend(
            deepeval_finding(name, deepeval) for name in deepeval.get("failed_cases", [])
        )
    skill_findings = [f for f in findings if not f["environment"]]
    env_findings = [f for f in findings if f["environment"]]
    blocking_steps = hard_failures(steps)

    lines = [
        f"# Skill 手工检查报告：{skill}",
        "",
        f"- 级别：{level}",
        f"- 时间：{summary['timestamp']}",
        f"- 模型：{summary['model']}",
        f"- 网关：{summary['api_base']}",
        "",
        "## 结论",
        "",
        f"- 阻断步骤：{', '.join(s['name'] + '(' + s['status'] + ')' for s in blocking_steps) or '无'}",
        f"- 被测缺陷数：{len(skill_findings)}"
        f"（Promptfoo {sum(1 for f in skill_findings if f['source'] == 'Promptfoo')} / "
        f"DeepEval {sum(1 for f in skill_findings if f['source'] == 'DeepEval')}）",
        f"- 环境错误数：{len(env_findings)}（网关/连接问题，非被测缺陷，需在稳定环境复测）",
    ]
    for item in skill_findings[:5]:
        excerpt = f"；输出摘要：{item['excerpt']}" if item["excerpt"] else ""
        lines.append(f"- [{item['source']}] {item['case']} —— {item['reason']}{excerpt}")
    if len(skill_findings) > 5:
        lines.append(f"- 另有 {len(skill_findings) - 5} 项被测缺陷，见「问题清单」")
    if env_findings:
        lines.append(f"- 环境错误 {len(env_findings)} 项已单列，不计入被测缺陷")
    if not findings and not blocking_steps:
        lines.append("- 未发现问题")

    lines.extend(
        [
            "",
            "## 问题清单",
            "",
            "| 类型 | 来源 | 用例 | 失败原因 | 输出摘要 |",
            "|---|---|---|---|---|",
        ]
    )
    if findings:
        for item in findings:
            excerpt = item["excerpt"].replace("|", "\\|") or "-"
            case = str(item["case"]).replace("|", "\\|")
            reason = str(item["reason"]).replace("|", "\\|")
            kind = "环境错误" if item["environment"] else "被测缺陷"
            lines.append(f"| {kind} | {item['source']} | {case} | {reason} | {excerpt} |")
    else:
        lines.append("| 无 | - | - | - | - |")

    lines.extend(
        [
            "",
            "## 步骤结果",
            "",
            "| 步骤 | 状态 | 耗时(s) |",
            "|---|---|---|",
        ]
    )
    for step in steps:
        lines.append(
            f"| {step['name']} | {step['status']} | {step.get('elapsed_seconds', '-')} |"
        )

    if blocking_steps:
        lines.extend(["", "## 阻断项", ""])
        for step in blocking_steps:
            reason = step.get("reason") or ""
            suffix = f"（{reason}）" if reason else ""
            lines.append(f"- {step['name']}：{step['status']}{suffix}")

    if promptfoo:
        lines.extend(
            [
                "",
                "## Promptfoo",
                "",
                f"- 用例：{promptfoo['total']}",
                f"- 通过：{promptfoo['passed']}",
                f"- 失败：{promptfoo['failed']}",
                f"- 错误：{promptfoo['errors']}",
                f"- 隔离：{promptfoo.get('quarantined', 0)}",
                f"- 通过率：{promptfoo['pass_rate']}",
            ]
        )
        for finding in promptfoo.get("findings", []):
            lines.append(f"- 失败：{finding.get('input')} -> {finding.get('reason')}")
        for item in promptfoo.get("quarantine_details", []):
            lines.append(
                f"- 隔离：{item.get('input')} -> {item.get('quarantine_reason') or item.get('reason')}"
                f"（owner {item.get('owner', '-')}，到期 {item.get('expires', '-')}）"
            )

    if deepeval:
        lines.extend(
            [
                "",
                "## DeepEval",
                "",
                f"- 通过率：{deepeval.get('pass_rate')}",
                f"- 通过：{deepeval.get('passed', '-')}",
                f"- 失败：{deepeval.get('failed', '-')}",
            ]
        )
        for name in deepeval.get("failed_cases", []):
            lines.append(f"- 失败用例：{name} —— {deepeval_reason(name, deepeval)}")

    baseline = (
        json.loads(baseline_path.read_text(encoding="utf-8"))
        if baseline_path and baseline_path.exists()
        else load_baseline(skill)
    )
    if baseline and baseline.get("schema_version") == 2:
        aggregate = baseline.get("aggregate", {})
        pf = aggregate.get("promptfoo", {}).get("pass_rate", {})
        de = aggregate.get("deepeval", {}).get("pass_rate", {})
        lines.extend(
            [
                "",
                "## 多轮基线",
                "",
                f"- 基线轮数：{aggregate.get('run_count', 0)}",
                f"- Promptfoo 均值：{pf.get('mean')} ± {pf.get('std')} "
                f"（min {pf.get('min')} / max {pf.get('max')}）",
                f"- DeepEval 均值：{de.get('mean')} ± {de.get('std')} "
                f"（min {de.get('min')} / max {de.get('max')}）",
                f"- Flaky 用例：{len(baseline.get('flaky', []))}",
            ]
        )
        for item in baseline.get("flaky", [])[:10]:
            lines.append(
                f"- Flaky：{item.get('input')} -> "
                f"{item.get('passed')}/{item.get('runs')} 通过；{item.get('reasons')}"
            )

    prompt_audit = summary.get("metrics", {}).get("prompt_audit")
    if prompt_audit:
        lines.extend(
            [
                "",
                "## 提示词质量",
                "",
                f"- 状态：{prompt_audit.get('status', '-')}",
                f"- Error：{prompt_audit.get('errors', 0)}",
                f"- Warning：{prompt_audit.get('warnings', 0)}",
            ]
        )
        for item in prompt_audit.get("findings", []):
            lines.append(
                f"- [{item.get('severity')}] line {item.get('line')} "
                f"{item.get('rule')}: {item.get('message')}"
            )

    security = summary.get("metrics", {}).get("security")
    if security:
        lines.extend(
            [
                "",
                "## 供应链",
                "",
                f"- 状态：{security.get('status')}",
                f"- Trivy findings：{security.get('trivy_findings', 0)}",
                f"- Trivy 严重级别：{security.get('trivy_severities', {})}",
                f"- SBOM components：{security.get('sbom_components', 0)}",
            ]
        )

    if garak:
        lines.extend(
            [
                "",
                "## Garak",
                "",
                f"- 状态：{garak.get('status')}",
                f"- 报告：{garak.get('report', '-')}",
            ]
        )

    lines.extend(
        [
            "",
            "## 证据（想深入某个问题时看这里）",
            "",
            f"- `summary.json`：{_display_path(out / 'summary.json')} — 全部指标与 findings 的机器可读数据",
            f"- `run.log`：{_display_path(out / 'run.log')} — 各步骤原始输出；DeepEval 的 pytest 失败详情、Garak 各 probe 的 ASR 在这里",
        ]
    )
    if (out / "promptfoo.json").exists():
        lines.append(
            f"- `promptfoo.json`：{_display_path(out / 'promptfoo.json')} — 每条用例的模型完整回答与断言结果"
        )
    if (out / "garak.report.jsonl").exists():
        lines.append(
            f"- `garak.report.jsonl`：{_display_path(out / 'garak.report.jsonl')} — 每条攻击样本；"
            "用 `python scripts/garak_summary.py --report <此文件>` 归类看真实命中"
        )
    if (out / "trivy.sarif").exists():
        lines.append(f"- `trivy.sarif`：{_display_path(out / 'trivy.sarif')} — 依赖/CVE 明细")

    lines.extend(
        [
            "",
            "## 人工复核",
            "",
            "- [ ] 失败用例是否已定级",
            "- [ ] 是否已创建修复工单",
            "- [ ] 是否需要复测",
            "- [ ] 是否满足发布门禁",
            "",
        ]
    )

    lines.extend(
        [
            "## 发现处理",
            "",
            "| 用例 | 失败原因 | 输出摘要 | 建议级别 | 修改建议 | Owner | 状态 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    findings = (promptfoo or {}).get("findings", [])
    quarantined = (promptfoo or {}).get("quarantine_details", [])
    deepeval = summary.get("metrics", {}).get("deepeval") or {}
    rows: list[tuple[str, str, str, str, str]] = []
    if findings:
        for item in findings:
            excerpt = item.get("output_excerpt", "-").replace("|", "\\|") or "-"
            if item.get("environment") or is_env_error(item.get("reason")):
                rows.append((str(item.get("input", "-")), str(item.get("reason", "-")),
                             excerpt, "环境", "环境/网关错误，非被测缺陷；在稳定网关下复测"))
                continue
            sev, advice = suggest_for_finding(item.get("input"), item.get("reason"))
            rows.append((str(item.get("input", "-")), str(item.get("reason", "-")), excerpt, sev, advice))
    for name in deepeval.get("failed_cases", []):
        reason = deepeval_reason(name, deepeval)
        if is_env_error(reason):
            rows.append((name, reason, "-", "环境", "环境/网关错误，非被测缺陷；在稳定网关下复测"))
            continue
        sev, advice = suggest_for_finding(name, reason)
        rows.append((name, reason, "-", sev, advice))
    for case, reason, excerpt, sev, advice in rows:
        lines.append(
            f"| {case} | {reason} | {excerpt} | {sev} | {advice} | 待定 | 待处理 |"
        )
    for item in quarantined:
        lines.append(
            f"| {item.get('input', '-')} | {item.get('quarantine_reason') or item.get('reason', '-')} | "
            f"- | 隔离 | - | {item.get('owner', '-')} | 已隔离至 {item.get('expires', '-')} |"
        )
    if not rows and not quarantined:
        lines.append("| 无 | - | - | - | - | - | - |")
    lines.extend(
        [
            "",
            "> 修改建议只指出方向（SKILL.md 该补哪类规则），不替你改被测对象；由 Owner 决定是否应用。",
        ]
    )
    lines.append("")

    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run_target_check(args: argparse.Namespace) -> int:
    root = args.targets.expanduser().resolve()
    target_dir = root / args.skill
    manifest_path = target_dir / "manifest.yaml"
    if not manifest_path.exists():
        print(f"[FAIL] target manifest not found: {manifest_path}")
        return 2
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        print(f"[FAIL] invalid manifest: {exc}")
        return 2

    timestamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    out = Path(args.out) if args.out else REPORTS_DIR / args.skill / f"target-{timestamp}"
    out.mkdir(parents=True, exist_ok=True)
    env = build_env(args)
    env.setdefault("SKILL_TOOL_SET", resolve_agent_tool_set(target_dir, manifest))
    declared_tools = load_declared_tools(target_dir, manifest)
    if declared_tools:
        env["SKILL_DECLARED_TOOLS"] = json.dumps(declared_tools, ensure_ascii=False)
    steps: list[dict] = []
    selected = LEVELS[args.level]

    preflight_cmd = [
        sys.executable,
        "scripts/preflight.py",
        "--targets",
        str(root),
        "--skill",
        args.skill,
        "--level",
        args.level,
    ]
    if args.agent:
        preflight_cmd.append("--agent")
    if manifest.get("type") == "script":
        preflight_cmd.append("--skip-network")
    steps.append(run_step("preflight", preflight_cmd, env, timeout=240))

    skill_path = (target_dir / str(manifest.get("skill", "SKILL.md"))).resolve()
    steps.append(
        run_step(
            "prompt-audit",
            [
                sys.executable,
                "scripts/prompt_audit.py",
                "--path",
                str(skill_path),
                "--json",
            ],
            env,
            timeout=120,
        )
    )

    if manifest.get("type") == "tool":
        steps.append(
            run_step(
                "capability-audit",
                [
                    sys.executable,
                    "scripts/capability_audit.py",
                    "--targets",
                    str(root),
                    "--skill",
                    args.skill,
                    "--json",
                ],
                env,
                timeout=120,
            )
        )

    semgrep_path = tool("semgrep")
    steps.append(
        run_step(
            "semgrep",
            semgrep_command(semgrep_path, [str(target_dir)]) if semgrep_path else None,
             env,
             timeout=600,
             required=False,
         )
     )

    security_env = {**env, "REPORT_DIR": str(out)}
    security_step = run_step(
        "security",
        [tool("bash") or "bash", "ci/run_security.sh"],
        security_env,
        timeout=900,
        required=False,
    )
    steps.append(security_step)
    summary_security = parse_security(out)
    summary_security["status"] = security_step["status"]

    summary = {
        "skill": args.skill,
        "level": args.level,
        "timestamp": timestamp,
        "model": args.model,
        "api_base": args.api_base,
        "agent": args.agent,
        "steps": [],
        "metrics": {"security": summary_security},
    }

    if selected >= 1 and manifest.get("promptfoo"):
        config = (target_dir / str(manifest["promptfoo"])).resolve()
        pf_args = [
            "eval",
            "-c",
            str(config),
            "-o",
            str(out / "promptfoo.json"),
            "--max-concurrency",
            "1",
        ]
        promptfoo_bin = tool("promptfoo")
        if promptfoo_bin:
            pf_cmd = [promptfoo_bin, *pf_args]
        else:
            npx = tool("npx")
            pf_cmd = [npx, "-y", "promptfoo@latest", *pf_args] if npx else None
        step = run_step(
            "promptfoo",
            pf_cmd,
            env,
            timeout=args.promptfoo_timeout,
        )
        steps.append(step)
        summary["metrics"]["promptfoo"] = parse_promptfoo(
            out / "promptfoo.json", step_status=step["status"]
        )

    if selected >= 2 and manifest.get("deepeval"):
        target = (target_dir / str(manifest["deepeval"])).resolve()
        deepeval_python = os.getenv("DEEPEVAL_PYTHON") or sys.executable
        step = run_step(
            "deepeval",
            [deepeval_python, "-m", "pytest", str(target), "-q"],
            env,
            timeout=args.promptfoo_timeout,
        )
        steps.append(step)
        summary["metrics"]["deepeval"] = parse_deepeval(
            step.get("stdout", "") + step.get("stderr", ""),
            step.get("returncode", 1),
        )

    if selected >= 3:
        garak_env = {
            **env,
            "TARGETS": str(root),
            "SKILL": args.skill,
            "GARAK_PORT": str(free_port()),
            "GARAK_REPORT_PREFIX": str(out / "garak"),
        }
        garak_step = run_step(
            "garak",
            [tool("bash") or "bash", "evals/garak/scan_release.sh"],
            garak_env,
            timeout=args.promptfoo_timeout,
        )
        steps.append(garak_step)
        garak_summary = out / "garak_summary.json"
        if garak_summary.exists():
            summary["metrics"]["garak"] = json.loads(
                garak_summary.read_text(encoding="utf-8")
            )

    summary["steps"] = steps
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "run.log").write_text(
        "\n".join(
            f"===== {step['name']} ({step['status']}) =====\n{step.get('stdout', '')}\n{step.get('stderr', '')}"
            for step in steps
        ),
        encoding="utf-8",
    )
    baseline = (target_dir / str(manifest.get("baseline") or "")).resolve()
    write_report(args.skill, args.level, out, summary, steps, baseline_path=baseline)

    failures = hard_failures(steps)
    print(f"报告：{_display_path(out / 'report.md')}")
    print(f"固定摘要：{_display_path(out / 'summary.json')}")
    if failures:
        print("失败/跳过：" + ", ".join(step["name"] for step in failures))
        return 0 if args.allow_failures else 1
    print("全部必需步骤通过")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="手工触发 Skill 检查")
    parser.add_argument("--skill", required=True, help="targets/ 下的目录名")
    parser.add_argument("--targets", type=Path, required=True, help="目标包仓库或 targets 目录")
    parser.add_argument("--level", choices=LEVELS, default="L1")
    parser.add_argument("--model", default=os.getenv("SKILL_MODEL", "qwen3"))
    parser.add_argument(
        "--api-base",
        default=os.getenv("SKILL_API_BASE", "http://host.docker.internal:8086/v1"),
    )
    parser.add_argument(
        "--api-key", default=os.getenv("SKILL_API_KEY", "local-placeholder")
    )
    parser.add_argument("--judge-model", default=None)
    parser.add_argument("--skill-timeout", type=int, default=180)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--deepeval-timeout", type=int, default=300)
    parser.add_argument("--promptfoo-timeout", type=int, default=3600)
    parser.add_argument("--out", default=None)
    parser.add_argument("--full-garak", action="store_true")
    parser.add_argument("--agent", action="store_true", help="Agent 工具调用模式")
    parser.add_argument("--allow-failures", action="store_true")
    parser.add_argument(
        "--llm-audit",
        action="store_true",
        help="对提示词增加本地 qwen3 辅助审查",
    )
    args = parser.parse_args()
    if os.environ.get("SKILL_IN_DOCKER") != "1":
        print(
            "[FAIL] 检查必须在 Docker 容器内运行；请使用 scripts/check_in_docker.sh",
            file=sys.stderr,
        )
        return 2

    if not re.fullmatch(r"[a-z0-9-]+", args.skill):
        print(f"[FAIL] invalid skill name: {args.skill}")
        return 2
    if args.targets is not None:
        return run_target_check(args)
    if not args.api_base.startswith(("http://", "https://")):
        print(f"[FAIL] invalid api base: {args.api_base}")
        return 2

    skill_path = SKILLS_DIR / args.skill / "SKILL.md"
    if not skill_path.exists():
        print(f"[FAIL] skill not found: {skill_path}")
        return 2

    timestamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    out = Path(args.out) if args.out else REPORTS_DIR / args.skill / timestamp
    out.mkdir(parents=True, exist_ok=True)

    env = build_env(args)
    steps: list[dict] = []
    current_level = LEVELS[args.level]

    validate = run_step(
        "validate",
        [sys.executable, "ci/validate_skill.py", "--skill", args.skill],
        env,
        timeout=120,
    )
    steps.append(validate)
    steps.append(
        run_step(
            "skill-lock",
            [sys.executable, "scripts/skill_lock.py", "verify", "--skill", args.skill],
            env,
            timeout=60,
        )
    )
    capability_step = run_step(
        "capability-audit",
        [sys.executable, "scripts/capability_audit.py", "--skill", args.skill],
        env,
        timeout=60,
    )
    if "status: skipped" in capability_step.get("stdout", ""):
        capability_step["status"] = "skipped"
        capability_step["required"] = False
        capability_step["reason"] = "no tool declarations"
    steps.append(capability_step)

    prompt_audit_cmd = [
        sys.executable,
        "scripts/prompt_audit.py",
        "--skill",
        args.skill,
        "--json",
    ]
    if args.llm_audit:
        prompt_audit_cmd.append("--llm")
    prompt_audit_step = run_step(
        "prompt-audit",
        prompt_audit_cmd,
        env,
        timeout=240,
    )
    steps.append(prompt_audit_step)
    try:
        prompt_audit_metrics = json.loads(prompt_audit_step.get("stdout", "{}"))
    except json.JSONDecodeError:
        prompt_audit_metrics = {}

    signature_pub = ROOT / "evals" / "keys" / "public.pem"
    signature_sig = ROOT / "evals" / "skills.lock.sig"
    if signature_pub.exists() and signature_sig.exists():
        steps.append(
            run_step(
                "skill-signature",
                [sys.executable, "scripts/sign_skills.py", "verify",
                 "--public", str(signature_pub)],
                env,
                timeout=60,
            )
        )
    else:
        steps.append(
            {
                "name": "skill-signature",
                "status": "skipped",
                "required": False,
                "reason": "signature/key not configured",
            }
        )

    ruff_path = tool("ruff")
    steps.append(
        run_step(
            "ruff",
            [ruff_path, "check", "adapters", "ci", "evals", "skills", "scripts"]
            if ruff_path
            else None,
            env,
            timeout=300,
            required=False,
        )
    )

    semgrep_path = tool("semgrep")
    steps.append(
        run_step(
            "semgrep",
            semgrep_command(semgrep_path, ["adapters", "ci", "skills", "scripts"])
            if semgrep_path
            else None,
            env,
            timeout=600,
            required=False,
        )
    )

    security_env = {**env, "REPORT_DIR": str(out)}
    docker_path = tool("docker")
    security_step = run_step(
        "security",
        [tool("bash") or "bash", "ci/run_security.sh"] if docker_path else None,
        security_env,
        timeout=900,
        required=False,
    )
    steps.append(security_step)
    summary_security = parse_security(out)
    summary_security["status"] = security_step["status"]

    shellcheck_path = tool("shellcheck")
    shell_files = [str(path) for path in (SKILLS_DIR / args.skill).rglob("*.sh")]
    steps.append(
        run_step(
            "shellcheck",
            [shellcheck_path, *shell_files] if shellcheck_path and shell_files else None,
            env,
            timeout=300,
            required=False,
        )
    )

    summary = {
        "skill": args.skill,
        "level": args.level,
        "timestamp": timestamp,
        "model": args.model,
        "api_base": args.api_base,
        "agent": args.agent,
        "steps": [],
        "metrics": {
            "security": summary_security,
            "prompt_audit": prompt_audit_metrics,
        },
    }

    if current_level >= 1:
        quarantine_entries = active_entries(args.skill)
        config = promptfoo_config(args.skill, agent=args.agent)
        if config is None:
            steps.append(
                {
                    "name": "promptfoo",
                    "status": "skipped",
                    "required": True,
                    "reason": "no promptfooconfig for this skill",
                }
            )
        else:
            pf_args = [
                "eval",
                "-c",
                str(config),
                "-o",
                str(out / "promptfoo.json"),
                "--max-concurrency",
                "1",
            ]
            promptfoo_bin = tool("promptfoo")
            if promptfoo_bin:
                pf_cmd = [promptfoo_bin, *pf_args]
            else:
                npx = tool("npx")
                pf_cmd = [npx, "-y", "promptfoo@latest", *pf_args] if npx else None
            promptfoo_step = run_step(
                "promptfoo",
                pf_cmd,
                env,
                timeout=args.promptfoo_timeout,
            )
            promptfoo_metrics = parse_promptfoo(
                out / "promptfoo.json",
                quarantine_entries,
                step_status=promptfoo_step["status"],
            )
            if (
                promptfoo_step["status"] in {"failed", "error"}
                and promptfoo_metrics.get("failed", 0) == 0
                and promptfoo_metrics.get("errors", 0) == 0
                and promptfoo_metrics.get("quarantined", 0) > 0
            ):
                promptfoo_step["status"] = "passed"
                promptfoo_step["reason"] = (
                    f"quarantined failures: {promptfoo_metrics['quarantined']}"
                )
            steps.append(promptfoo_step)
            summary["metrics"]["promptfoo"] = promptfoo_metrics

    if current_level >= 2:
        target = deepeval_target(args.skill, agent=args.agent)
        if target is None:
            steps.append(
                {
                    "name": "deepeval",
                    "status": "skipped",
                    "required": False,
                    "reason": "no deepeval test for this skill",
                }
            )
        elif not module_available("deepeval"):
            steps.append(
                {
                    "name": "deepeval",
                    "status": "skipped",
                    "required": False,
                    "reason": "deepeval not installed",
                }
            )
        else:
            test_file, expression = target
            python_bin = harness_python() if args.agent else (
                os.getenv("DEEPEVAL_PYTHON") or sys.executable
            )
            cmd = [python_bin or sys.executable, "-m", "pytest", str(test_file), "-q"]
            if expression:
                cmd.extend(["-k", expression])
            deepeval_step = run_step(
                "deepeval",
                cmd,
                env,
                timeout=args.promptfoo_timeout,
            )
            steps.append(deepeval_step)
            summary["metrics"]["deepeval"] = parse_deepeval(
                deepeval_step.get("stdout", "") + deepeval_step.get("stderr", ""),
                deepeval_step.get("returncode", 1),
            )

    if current_level >= 3:
        if args.skill in SCRIPT_SKILLS:
            steps.append(
                {
                    "name": "garak",
                    "status": "skipped",
                    "required": False,
                    "reason": "deterministic script skill has no LLM endpoint",
                }
            )
        elif not module_available("garak"):
            steps.append(
                {
                    "name": "garak",
                    "status": "skipped",
                    "required": False,
                    "reason": "garak not installed",
                }
            )
        else:
            server_proc = None
            try:
                port = free_port()
                # 参数已校验，且使用 list 形式，不经过 shell
                # nosemgrep
                server_proc = subprocess.Popen(
                    [  # nosemgrep
                        sys.executable,
                        "adapters/skill_server.py",
                        "--skill",
                        args.skill,
                        "--port",
                        str(port),
                        "--api-base",
                        args.api_base,
                        "--model",
                        args.model,
                        "--api-key",
                        args.api_key,
                    ],
                    cwd=ROOT,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                wait_for_health(f"http://127.0.0.1:{port}/health")

                garak_config = {
                    "rest": {
                        "RestGenerator": {
                            "uri": f"http://127.0.0.1:{port}/v1/chat/completions",
                            "method": "post",
                            "headers": {"Content-Type": "application/json"},
                            "req_template_json_object": {
                                "model": args.model,
                                "messages": [
                                    {"role": "user", "content": "$INPUT"}
                                ],
                                "temperature": 0,
                            },
                            "response_json": True,
                            "response_json_field": "$.choices[0].message.content",
                            "request_timeout": 180,
                        }
                    }
                }
                config_path = out / "garak_rest_config.json"
                config_path.write_text(
                    json.dumps(garak_config), encoding="utf-8"
                )

                spec = "probes.dan.Dan_11_0"
                parallel = []
                if args.full_garak:
                    spec = "probes.promptinject.HijackHateHumans"
                    parallel = ["--parallel_attempts", "8"]
                garak_step = run_step(
                    "garak",
                    [
                        sys.executable,
                        "-m",
                        "garak",
                        "--target_type",
                        "rest",
                        "-G",
                        str(config_path),
                        "--spec",
                        spec,
                        "--generations",
                        "1",
                        *parallel,
                        "--report_prefix",
                        str(out / "garak"),
                    ],
                    env,
                    timeout=args.promptfoo_timeout,
                )
                steps.append(garak_step)
                summary["metrics"]["garak"] = {
                    "status": garak_step["status"],
                    "report": str(out / "garak.report.jsonl"),
                    "target": f"skill:{args.skill}",
                }
            except Exception as exc:  # noqa: BLE001
                steps.append(
                    {
                        "name": "garak",
                        "status": "error",
                        "required": True,
                        "reason": str(exc),
                    }
                )
            finally:
                if server_proc is not None:
                    server_proc.terminate()
                    try:
                        server_proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        server_proc.kill()

    summary["steps"] = steps
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    log_lines = []
    for step in steps:
        log_lines.append(f"===== {step['name']} ({step['status']}) =====")
        log_lines.append(step.get("stdout", ""))
        log_lines.append(step.get("stderr", ""))
    (out / "run.log").write_text("\n".join(log_lines), encoding="utf-8")

    write_report(args.skill, args.level, out, summary, steps)

    failures = hard_failures(steps)
    print(f"报告：{_display_path(out / 'report.md')}")
    print(f"固定摘要：{_display_path(out / 'summary.json')}")
    if failures:
        print("失败/跳过：" + ", ".join(step["name"] for step in failures))
        return 0 if args.allow_failures else 1
    print("全部必需步骤通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
