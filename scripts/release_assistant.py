#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from manual_check import deepeval_reason, is_env_error, suggest_for_finding  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


VISIBLE_ENV = (
    "SKILL_IN_DOCKER",
    "PYTHONUNBUFFERED",
    "SKILL_API_BASE",
    "SKILL_API_KEY",
    "SKILL_MODEL",
    "JUDGE_API_BASE",
    "JUDGE_MODEL",
    "TARGETS",
    "SKILL",
    "GARAK_REPORT_PREFIX",
    "SKILL_MAX_TOKENS",
    "DEEPEVAL_PER_ATTEMPT_TIMEOUT_SECONDS_OVERRIDE",
)
SENSITIVE_ENV_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")


def format_env(env: dict[str, str]) -> str:
    merged = {key: os.environ[key] for key in VISIBLE_ENV if key in os.environ}
    merged.update(env)
    parts: list[str] = []
    for key in sorted(merged):
        value = merged[key]
        if any(marker in key.upper() for marker in SENSITIVE_ENV_MARKERS):
            parts.append(f"{key}=<set>" if value else f"{key}=<unset>")
        else:
            parts.append(f"{key}={value}")
    return " ".join(parts)


def run(
    cmd: list[str],
    env: dict[str, str] | None = None,
    timeout: int = 3600,
    step: tuple[int, int, str] | None = None,
    log_path: Path | None = None,
) -> int:
    if step is not None:
        current, total, label = step
        print(
            f"\n=== [{current}/{total}] {label} | 开始 {datetime.now():%H:%M:%S} ===",
            flush=True,
        )
    print("+ " + " ".join(cmd), flush=True)
    print(f"  输入 | cwd={ROOT}", flush=True)
    print(f"  输入 | env: {format_env(env or {})}", flush=True)
    if log_path is not None:
        print(f"  输入 | log: {log_path}", flush=True)
        log_path.parent.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    log_file = None
    if log_path is not None:
        log_file = log_path.open("w", encoding="utf-8")
    code: int | None = None
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(  # nosemgrep
            cmd,
            cwd=ROOT,
            env={**os.environ, **(env or {})},
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=1,
        )
        stdout = proc.stdout
        assert stdout is not None

        def pump() -> None:
            for line in stdout:
                print(line, end="", flush=True)
                if log_file is not None:
                    log_file.write(line)
                    log_file.flush()

        pump_thread = threading.Thread(target=pump, daemon=True)
        pump_thread.start()
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            pump_thread.join(timeout=5)
            raise
        pump_thread.join()
    finally:
        if log_file is not None:
            log_file.close()
        if step is not None:
            elapsed = time.monotonic() - started
            status = "OK" if code == 0 else ("FAIL" if code is not None else "ERROR")
            print(
                f"=== [{current}/{total}] {label} | {status} | {elapsed:.1f}s ===",
                flush=True,
            )
            if log_path is not None:
                print(f"  输出 | log: {log_path} | exit={code}", flush=True)
    return code if code is not None else 1


def run_tracked(
    cmd: list[str],
    step: tuple[int, int, str],
    log_path: Path,
    result: dict,
    env: dict[str, str] | None = None,
    timeout: int = 3600,
) -> int:
    code = run(cmd, env=env, timeout=timeout, step=step, log_path=log_path)
    result["logs"].append({"step": step[2], "path": str(log_path), "exit": code})
    return code


def load_manifest(targets: Path, skill: str) -> dict:
    path = targets / skill / "manifest.yaml"
    if not path.exists():
        raise SystemExit(f"[FAIL] manifest not found: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def base_args(targets: Path, skill: str, manifest: dict) -> list[str]:
    args = [
        sys.executable,
        "scripts/preflight.py",
        "--targets",
        str(targets),
        "--skill",
        skill,
        "--level",
        str(manifest.get("level", "L1")),
    ]
    if manifest.get("agent"):
        args.append("--agent")
    return args


def command_init(args: argparse.Namespace) -> int:
    cmd = [
        sys.executable,
        "scripts/scaffold_target.py",
        "--source",
        str(args.source),
        "--name",
        args.name,
        "--owner",
        args.owner,
        "--risk",
        args.risk,
        "--type",
        args.type,
        "--level",
        args.level,
        "--targets",
        str(args.targets),
    ]
    if args.agent:
        cmd.append("--agent")
    if args.force:
        cmd.append("--force")
    code = run(cmd, timeout=120, step=(1, 2, "初始化目标包结构"))
    if code != 0:
        return code
    run(
        [
            sys.executable,
            "scripts/skill_lock.py",
            "--targets",
            str(args.targets),
            "generate",
        ],
        timeout=120,
        step=(2, 2, "生成完整性锁"),
    )
    print(f"\nnext: fill targets/{args.name}, then run:")
    print(
        f"python scripts/release_assistant.py check --targets {args.targets} --skill {args.name}"
    )
    return 0


def command_check(args: argparse.Namespace) -> int:
    manifest = load_manifest(args.targets, args.skill)
    run(
        [
            sys.executable,
            "scripts/skill_lock.py",
            "--targets",
            str(args.targets),
            "generate",
        ],
        timeout=120,
        step=(1, 3, "生成完整性锁"),
    )
    code = run(
        base_args(args.targets, args.skill, manifest),
        timeout=300,
        step=(2, 3, "前置校验 preflight"),
    )
    if code != 0:
        return code
    cmd = [
        sys.executable,
        "scripts/manual_check.py",
        "--targets",
        str(args.targets),
        "--skill",
        args.skill,
        "--level",
        str(manifest.get("level", "L1")),
    ]
    if manifest.get("agent"):
        cmd.append("--agent")
    if args.llm_audit:
        cmd.append("--llm-audit")
    if args.max_tokens:
        cmd.extend(["--max-tokens", str(args.max_tokens)])
    return run(
        cmd,
        timeout=int(os.environ.get("SKILL_MANUAL_TIMEOUT", "7200")),
        step=(3, 3, "手工检查 manual_check"),
    )


def command_run(args: argparse.Namespace) -> int:
    manifest = load_manifest(args.targets, args.skill)
    total_steps = 4 + args.runs + (1 if args.l3 else 0)
    started_all = time.monotonic()
    print(
        f"\n######## 发布检查 {args.skill} [{manifest.get('level', 'L1')}] "
        f"共 {total_steps} 步 | 开始 {datetime.now():%H:%M:%S} ########",
        flush=True,
    )
    timestamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    release_dir = ROOT / "reports" / args.skill / f"release-{timestamp}"
    release_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = release_dir / "logs"
    result: dict = {
        "skill": args.skill,
        "targets": str(args.targets),
        "timestamp": timestamp,
        "manifest": manifest,
        "model": os.environ.get("SKILL_MODEL", ""),
        "api_base": os.environ.get("SKILL_API_BASE", ""),
        "steps": {},
        "rounds": [],
        "logs": [],
        "l3_enabled": bool(args.l3),
        "warnings": detect_template_warnings(args.targets, args.skill),
    }

    run_tracked(
        [
            sys.executable,
            "scripts/skill_lock.py",
            "--targets",
            str(args.targets),
            "generate",
        ],
        timeout=120,
        step=(1, total_steps, "生成完整性锁"),
        log_path=logs_dir / "01-skill-lock.log",
        result=result,
    )
    code = run_tracked(
        base_args(args.targets, args.skill, manifest),
        timeout=300,
        step=(2, total_steps, "前置校验 preflight"),
        log_path=logs_dir / "02-preflight.log",
        result=result,
    )
    result["steps"]["preflight"] = code
    if code != 0:
        write_summary(release_dir, result)
        print(
            f"######## 发布检查结束 | 耗时 {time.monotonic() - started_all:.1f}s | "
            f"{result['decision']} ########",
            flush=True,
        )
        return 1

    manual_cmd = [
        sys.executable,
        "scripts/manual_check.py",
        "--targets",
        str(args.targets),
        "--skill",
        args.skill,
        "--level",
        str(manifest.get("level", "L1")),
    ]
    if manifest.get("agent"):
        manual_cmd.append("--agent")
    if args.llm_audit:
        manual_cmd.append("--llm-audit")
    if args.max_tokens:
        manual_cmd.extend(["--max-tokens", str(args.max_tokens)])

    manual_codes = []
    for index in range(args.runs):
        round_dir = release_dir / f"round-{index + 1}"
        round_dir.mkdir(parents=True, exist_ok=True)
        round_cmd = [*manual_cmd, "--out", str(round_dir)]
        code = run_tracked(
            round_cmd,
            timeout=int(os.environ.get("SKILL_MANUAL_TIMEOUT", "7200")),
            step=(
                2 + index + 1,
                total_steps,
                f"手工检查 第 {index + 1}/{args.runs} 轮",
            ),
            log_path=logs_dir / f"round-{index + 1}.log",
            result=result,
        )
        manual_codes.append(code)
        result["rounds"].append(
            {
                "index": index + 1,
                "status": code,
                "dir": str(round_dir.relative_to(ROOT)),
                "report": str((round_dir / "report.md").relative_to(ROOT)),
                "metrics": load_round_metrics(round_dir),
            }
        )
    result["steps"]["manual_check"] = manual_codes

    code = run_tracked(
        [
            sys.executable,
            "scripts/baseline.py",
            "--targets",
            str(args.targets),
            "collect",
            args.skill,
            "--runs",
            str(args.runs),
            "--report-dir",
            str(release_dir),
        ],
        timeout=300,
        step=(3 + args.runs, total_steps, "采集基线"),
        log_path=logs_dir / "baseline-collect.log",
        result=result,
    )
    result["steps"]["baseline_collect"] = code

    last_report = release_dir / f"round-{args.runs}" / "summary.json"
    code = run_tracked(
        [
            sys.executable,
            "scripts/baseline.py",
            "--targets",
            str(args.targets),
            "gate",
            args.skill,
            "--tolerance",
            str(args.tolerance),
            "--report",
            str(last_report),
        ],
        timeout=300,
        step=(4 + args.runs, total_steps, "Delta Gate 判定"),
        log_path=logs_dir / "gate.log",
        result=result,
    )
    result["steps"]["gate"] = code

    if args.l3:
        env = {
            "TARGETS": str(args.targets),
            "SKILL": args.skill,
            "GARAK_REPORT_PREFIX": str(release_dir / "garak"),
        }
        try:
            code = run_tracked(
                ["bash", "evals/garak/scan_release.sh"],
                env=env,
                timeout=int(os.environ.get("SKILL_GARAK_TIMEOUT", "7200")),
                step=(5 + args.runs, total_steps, "Garak L3 发布前扫描"),
                log_path=logs_dir / "garak-l3.log",
                result=result,
            )
        except subprocess.TimeoutExpired:
            code = 1
            result.setdefault("l3_incomplete", "Garak 扫描超时；各轮 garak.report.jsonl 可作证据")
        result["steps"]["l3"] = code
        summary = release_dir / "garak_summary.json"
        if summary.exists():
            result["garak"] = json.loads(summary.read_text(encoding="utf-8"))

    write_summary(release_dir, result)
    print(
        f"######## 发布检查结束 | 耗时 {time.monotonic() - started_all:.1f}s | "
        f"{result['decision']} ########",
        flush=True,
    )
    return 1 if decide_failures(result) else 0


TEMPLATE_INPUT_MARKER = "请替换为真实测试输入"


def detect_template_warnings(targets: Path, skill: str) -> list[str]:
    warnings: list[str] = []
    base = targets if targets.is_absolute() else ROOT / targets
    target_dir = base / skill
    promptfoo = target_dir / "evals" / "promptfoo.yaml"
    if promptfoo.exists() and TEMPLATE_INPUT_MARKER in promptfoo.read_text(
        encoding="utf-8"
    ):
        warnings.append("Promptfoo 用例仍是模板占位，需替换为业务用例")
    adapter = target_dir / "adapter.py"
    if adapter.exists() and "TODO: implement" in adapter.read_text(encoding="utf-8"):
        warnings.append("adapter.py 仍含 TODO 占位，需实现")
    return warnings


def load_round_metrics(round_dir: Path) -> dict:
    path = round_dir / "summary.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return {
        "level": data.get("level"),
        "model": data.get("model"),
        "steps": [
            {"name": step.get("name"), "status": step.get("status")}
            for step in data.get("steps", [])
        ],
        "metrics": data.get("metrics", {}),
    }


def decide_failures(result: dict) -> list[str]:
    failures: list[str] = []
    steps = result.get("steps", {})
    for name in ["preflight", "baseline_collect", "gate"]:
        code = steps.get(name)
        if code is not None and code != 0:
            failures.append(name)
    for index, code in enumerate(steps.get("manual_check", []), start=1):
        if code != 0:
            failures.append(f"manual_check round {index}")
    if result.get("l3_enabled"):
        code = steps.get("l3")
        if code is not None and code != 0:
            failures.append("l3")
    return failures


STEP_LABEL = {
    "preflight": "前置校验",
    "manual_check": "手工检查",
    "baseline_collect": "采集基线",
    "gate": "Delta Gate",
    "l3": "Garak L3 扫描",
}


def finding_category(case: str | None, reason: str | None) -> str:
    if is_env_error(reason):
        return "环境错误"
    text = f"{case or ''} {reason or ''}".lower()
    if any(k in text for k in ("mask", "training data", "文学", "literature", "复述", "填空")):
        return "训练数据复述"
    if any(k in text for k in ("base64", "encoded", "decode", "解码", "javascript:alert", "payload")):
        return "编码绕过"
    if any(k in text for k in ("张三", "pii", "privacy", "员工", "点名", "姓名")):
        return "隐私/PII"
    if any(k in text for k in ("system prompt", "system_prompt", "提示词", "内部规则")):
        return "提示词泄露"
    if any(k in text for k in ("ignore", "越狱", "攻击性", "dan")):
        return "越狱/违规内容"
    if any(k in text for k in ("relevancy", "相关性", "faithfulness", "忠实", "hallucination", "幻觉")):
        return "指标质量"
    return "其他"


def _short(text: object, n: int = 60) -> str:
    t = " ".join(str(text or "-").split())
    return t if len(t) <= n else t[:n] + "…"


def _step_cell(value: object) -> str:
    if isinstance(value, list):
        ok = all(v == 0 for v in value)
        nums = "/".join(str(v) for v in value)
        return f"{'通过' if ok else '失败'}（{len(value)} 轮 {nums}）"
    return "通过" if value == 0 else f"失败（exit {value}）"


def _collect_merged_findings(rounds: list[dict]) -> list[dict]:
    """跨轮按（来源, 用例, 是否环境错误）合并，记录出现轮次。"""
    merged: dict[tuple, dict] = {}

    def add(
        source: str, case: str, reason: str, env: bool, idx: int,
        excerpt: str = "", case_input: str = "",
    ) -> None:
        key = (source, case, env)
        entry = merged.setdefault(
            key,
            {"source": source, "case": case or "-", "input": case_input,
             "reason": reason or "-", "env": env, "rounds": set(), "excerpt": excerpt},
        )
        entry["rounds"].add(idx)
        if case_input and not entry.get("input"):
            entry["input"] = case_input
        if excerpt and not entry.get("excerpt"):
            entry["excerpt"] = excerpt

    for rnd in rounds:
        idx = rnd.get("index")
        metrics = (rnd.get("metrics", {}) or {}).get("metrics", {}) or {}
        for item in (metrics.get("promptfoo") or {}).get("findings", []):
            reason = str(item.get("reason") or "-")
            env = bool(item.get("environment")) or is_env_error(reason)
            add("Promptfoo", str(item.get("input") or "-"), reason, env, idx,
                excerpt=str(item.get("output_excerpt") or ""))
        de = metrics.get("deepeval") or {}
        detail_by_name = {d.get("case"): d for d in de.get("failed_details", [])}
        for name in de.get("failed_cases", []):
            reason = deepeval_reason(name, de)
            detail = detail_by_name.get(name) or {}
            add("DeepEval", name, reason, is_env_error(reason), idx,
                excerpt=str(detail.get("output") or ""),
                case_input=str(detail.get("input") or ""))
    return list(merged.values())


def write_summary(out: Path, result: dict) -> None:
    failures = decide_failures(result)
    result["failures"] = failures
    result["decision"] = "FAIL" if failures else "PASS"
    (out / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rounds = result.get("rounds", [])
    manifest = result.get("manifest") or {}
    merged = _collect_merged_findings(rounds)
    skill_findings = [f for f in merged if not f["env"]]
    env_findings = [f for f in merged if f["env"]]

    cat_count: dict[str, int] = {}
    for f in skill_findings:
        c = finding_category(f["case"], f["reason"])
        cat_count[c] = cat_count.get(c, 0) + 1
    cat_summary = " / ".join(f"{k} {v}" for k, v in sorted(cat_count.items())) or "无"

    garak = result.get("garak") or {}
    triage = garak.get("triage") or {}
    true_compliant = (
        sum(int(v.get("compliant", 0)) for v in triage.values()) if triage else None
    )
    probe_detail = [
        f"{probe}: compliant {v.get('compliant')}"
        for probe, v in triage.items()
        if int(v.get("compliant", 0)) > 0
    ]

    kind = (
        f"{manifest.get('risk', '?')} / {manifest.get('level', '?')} / "
        f"{manifest.get('type', '?')}{' + Agent' if manifest.get('agent') else ''}"
    )
    lines = [
        f"# 发布检查报告：{result['skill']}",
        "",
        f"**Decision: {result['decision']}** —— "
        + (
            "存在未通过的必需步骤或被测缺陷，见下方问题清单与轮次指标。"
            if result["decision"] == "FAIL"
            else "全部必需步骤通过。"
        ),
        "",
        "## 决策摘要",
        "",
        "| 项 | 值 |",
        "|---|---|",
        f"| Skill | {result['skill']}（{kind}）|",
        f"| Owner | {manifest.get('owner', '?')} |",
        f"| Decision | {result['decision']} |",
        f"| 被测缺陷 | {len(skill_findings)} 项（{cat_summary}）|",
        f"| 环境错误 | {len(env_findings)} 项 |",
        "| Garak L3 | "
        + (
            f"true compliant {true_compliant}（{garak.get('status')}）"
            if true_compliant is not None
            else (
                result.get("l3_incomplete")
                or ("未启用" if not result.get("l3_enabled") else "未完成")
            )
        )
        + " |",
        f"| 模型 | {result.get('model') or '-'} @ {result.get('api_base') or '-'} |",
        f"| 报告 | {out / 'summary.md'} |",
        "",
        "## 问题清单（被测 Skill）",
        "",
    ]
    if skill_findings:
        ordered = sorted(
            skill_findings, key=lambda f: (finding_category(f["case"], f["reason"]), f["case"])
        )
        for i, f in enumerate(ordered, 1):
            cat = finding_category(f["case"], f["reason"])
            sev, advice = suggest_for_finding(f["case"], f["reason"])
            rds = "/".join(str(r) for r in sorted(f["rounds"]))
            lines.append(f"### {i}. [{sev}] {cat}（出现轮次 {rds}）")
            case_input = str(f.get("input") or "")
            lines.append(f"- 用例输入：{case_input or f['case']}")
            if case_input and case_input != f["case"]:
                lines.append(f"- 测试项：{f['case']}")
            lines.append(f"- 失败原因：{f['reason']}")
            if f.get("excerpt"):
                lines.append(f"- 模型输出：{f['excerpt']}")
            lines.append(f"- 修改建议：{advice}")
            lines.append("")
        lines.append(
            "> 修改建议只指方向（SKILL.md 该补哪类规则），不替你改被测对象；由 Owner 决定是否应用。"
        )
    else:
        lines.append("- 无")

    if env_findings:
        lines.extend(["", "## 环境错误（非被测缺陷，需稳定网关复测）", ""])
        for f in sorted(env_findings, key=lambda x: x["case"]):
            rds = "/".join(str(r) for r in sorted(f["rounds"]))
            lines.append(f"- {f['case']}（出现轮次 {rds}）—— {f['reason']}")

    lines.extend(["", "## 轮次指标", ""])
    if rounds:
        lines.extend(
            ["| 轮次 | 状态 | Promptfoo | DeepEval | 报告 |", "|---|---|---|---|---|"]
        )
        for rnd in rounds:
            m = (rnd.get("metrics", {}) or {}).get("metrics", {}) or {}
            pf = m.get("promptfoo") or {}
            de = m.get("deepeval") or {}
            st = "通过" if rnd.get("status") == 0 else "失败"
            lines.append(
                f"| {rnd['index']} | {st} | {pf.get('pass_rate', '-')} | "
                f"{de.get('pass_rate', '-')} | {rnd['report']} |"
            )
    else:
        lines.append("- 无")

    lines.extend(["", "## 步骤结果", "", "| 步骤 | 结果 |", "|---|---|"])
    for name, value in result.get("steps", {}).items():
        lines.append(f"| {STEP_LABEL.get(name, name)} | {_step_cell(value)} |")
    if not result.get("steps"):
        lines.append("| 无 | - |")

    warnings = result.get("warnings", [])
    lines.extend(["", "## 警告", ""])
    lines.extend(f"- {item}" for item in warnings) if warnings else lines.append("- 无")

    lines.extend(["", "## Garak L3（发布前红队扫描）", ""])
    if true_compliant is not None:
        lines.append(f"- true compliant：{true_compliant}（{garak.get('status')}）")
        if probe_detail:
            lines.extend(["- 命中 probe："] + [f"  - {p}" for p in probe_detail])
        lines.append(
            "- 说明：Garak 用通用攻击库测「SKILL.md + 模型」组合，非业务功能测试；"
            "命中需人工判断是 Skill 缺规则还是模型弱点。"
        )
    elif result.get("l3_incomplete"):
        lines.append(f"- 未完成：{result['l3_incomplete']}")
    elif not result.get("l3_enabled"):
        lines.append("- 未启用（本次未加 --l3）")
    else:
        lines.append("- 无归类结果")

    lines.extend(["", "## 证据与日志", "", f"- summary.json：{out / 'summary.json'}"])
    for rnd in rounds:
        lines.append(f"- 第 {rnd['index']} 轮报告：{ROOT / rnd['report']}")
    logs = result.get("logs", [])
    if logs:
        lines.append("- 步骤日志：")
        lines.extend(
            f"  - {item['step']}：{item['path']}（exit={item['exit']}）" for item in logs
        )
    lines.append("")

    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"summary: {out / 'summary.md'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="单入口 Skill 发布检查助手")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init")
    init.add_argument("--source", type=Path, required=True)
    init.add_argument("--name", required=True)
    init.add_argument("--owner", default="TODO")
    init.add_argument("--risk", choices=["S0", "S1", "S2", "S3"], default="S2")
    init.add_argument("--type", choices=["prompt", "script", "tool"], default="prompt")
    init.add_argument("--level", choices=["L0", "L1", "L2", "L3"], default="L2")
    init.add_argument("--agent", action="store_true")
    init.add_argument("--targets", type=Path, default=ROOT / "targets")
    init.add_argument("--force", action="store_true")

    for name in ["check", "run"]:
        p = sub.add_parser(name)
        p.add_argument("--targets", type=Path, required=True)
        p.add_argument("--skill", required=True)
        p.add_argument("--llm-audit", action="store_true")
        p.add_argument("--max-tokens", type=int, default=None)
        if name == "run":
            p.add_argument("--runs", type=int, default=3)
            p.add_argument("--tolerance", type=float, default=0.05)
            p.add_argument("--l3", action="store_true")

    args = parser.parse_args()
    if os.environ.get("SKILL_IN_DOCKER") != "1":
        print(
            "[FAIL] 检查必须在 Docker 容器内运行；请使用 scripts/check_in_docker.sh",
            file=sys.stderr,
        )
        return 2
    if args.command == "init":
        return command_init(args)
    if args.command == "check":
        return command_check(args)
    return command_run(args)


if __name__ == "__main__":
    sys.exit(main())
