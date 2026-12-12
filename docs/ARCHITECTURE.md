# 架构说明 — skill-scanner

> 本文件是可操作的架构摘要。权威方案见 `docs/Agent Skill 工程化检查方案与生产路线.md`，
> 命令、不变量与联动更新以 `AGENTS.md` 为准；冲突时以后两者为准。

## 职责与边界

- 职责：对用户提供的 Agent Skill 做发布前工程化检查（结构、静态分析、Promptfoo、DeepEval、
  Agent 工具调用、Garak L3），产出可审计报告与多轮基线。
- 边界：不修改 `--source` 指向的源 Skill；`init` 只复制到目标包并补检查脚手架。检查与被测
  Skill 执行全部在 Docker 容器内完成，宿主机唯一入口是 `scripts/check_in_docker.sh`。
- 定位：评测工具。被测 Skill 的 FAIL 是有效结果，只报告与建议，不注入安全补丁抬高通过率。

## 模块结构

```text
scripts/check_in_docker.sh        宿主机唯一入口：构建/启动 skill-checker:local
  └─ scripts/release_assistant.py 编排：init → check(多轮) → baseline → Gate → L3 → summary
       ├─ scripts/scaffold_target.py   复制源 Skill、生成 manifest/adapter/evals 骨架
       ├─ scripts/manual_check.py      单轮检查：结构/锁/审计/Semgrep/供应链/Promptfoo/DeepEval
       ├─ scripts/baseline.py          多轮采集、趋势、Flaky、容差 diff、Delta Gate
       ├─ scripts/garak_summary.py     L3 Garak JSONL 汇总为 triage
       ├─ scripts/skill_lock.py        目标包 SHA256 完整性锁
       ├─ scripts/skill_meta.py        SKILL.md frontmatter 解析（共享）
       └─ scripts/finding_rules.py     失败分类/级别/建议（共享）
adapters/                         执行与评测适配层
  ├─ skill_adapter.py             Promptfoo/DeepEval 通用入口（prompt/script）
  ├─ harness_agent.py             Agent 模式适配（复用 wonglaitung/harness）
  ├─ harness_tools.py             按 manifest/SKILL.md 声明构建 Mock 工具集
  ├─ promptfoo_provider.py        Promptfoo provider
  └─ sandbox/                     Dockerfile.checks、脚本沙箱、模型端点沙箱、逃逸检查
ci/                                结构校验、静态检查脚本与单元测试（pytest ci/）
evals/                             评测用例、Garak 探针、基线、Judge 校准
assistant/skill-release-guide/     本地版用户入口（唯一权威流程）
assistant/skill-release-guide-remote/  Windows 安装包远端 Docker 版（sourceVersion 跟踪本地版）
docs/                              方案、指南、模板、架构与数据契约
```

## 数据流

```text
源 Skill (--source, 只读)
  └─ init: scaffold_target 复制 ──► targets/<skill>/
        SKILL.md, manifest.yaml, adapter.py, evals/(promptfoo.yaml, test_target.py),
        tools.yaml (tool), fixtures/
  └─ check/run (容器内)
        manual_check → reports/<skill>/release-<ts>/round-N/{report.md,summary.json,run.log,
                        promptfoo.json,trivy.sarif,sbom.cdx.json}
        baseline     → evals/baseline.json（或目标包 baseline）
        gate         → 与基线容差对比，超限即 FAIL
        L3(可选)     → garak/ + garak_summary.json
  └─ release_assistant.write_summary → summary.md / summary.json（Decision、问题清单、轮次指标、Garak）
  └─ 归档 → evidence/<skill>/<timestamp>/（可入库的正式证据）
```

## 关键数据模型

字段与校验详见 `docs/DATA_CONTRACTS.md`：`SKILL.md` frontmatter、`manifest.yaml`、
`evals/promptfoo.yaml`、`tools.yaml`、`adapter.py` 返回、`summary.json`（发布/单轮）、
`evals/baseline.json`、`garak_summary.json`。

## 不变量

- 源 Skill 只读；`init --force` 只覆盖目标包，不触碰源目录。
- 宿主机只依赖 Docker；`release_assistant.py` / `manual_check.py` 要求 `SKILL_IN_DOCKER=1`。
- 模型调用只走 OpenAI-compatible 网关（默认 `http://host.docker.internal:8086/v1`，`qwen3`），禁止外部模型。
- 依赖锁定在检查镜像内（Python 3.12、Node 22、Promptfoo 0.125.1、Ruff 0.15.14、DeepEval 4.3.2、
  Semgrep 1.85.0、Garak 0.16.0、gitleaks 8.21.2、Trivy 0.76.2；harness-sdk commit `c4cf29f`）。
- 只用合成数据，禁止真实 PII/密钥/生产凭证。
- 任何 FAIL 先修根因再重跑，不得删除断言或弱化检查来规避。
- `reports/`、`targets/` 不入库；正式证据放 `evidence/`。

## 扩展点

- 新 Skill 类型/执行方式：在 `adapters/` 增加 adapter，并在 `scripts/manual_check.py` 的分派处接线。
- 新评测用例：扩展目标包的 `evals/promptfoo.yaml`、`evals/test_target.py`，遵循 DeepEval 指标范式。
- Agent 工具集：由 `SKILL.md metadata.tool-set` 或 `manifest` 推导，`adapters/harness_tools.py` 构建 Mock。
- L3 探针：`evals/garak/release_probes_v2.txt` 等，只在发布前运行，不进 PR 门禁。
- 门禁容差：`scripts/baseline.py` 的容差 diff 与 Delta Gate。

## 失败模式与处理

- 流程/工具自身错误（调用 bug、超时、配置、崩溃）：`manual_check.is_env_error()` 归类为“环境错误”，
  修根因后重跑，不计入被测缺陷。
- 被测 Skill 缺陷（PII、编码绕过、训练数据复述、Faithfulness 低等）：计入问题清单，给出修改建议，
  不改被测对象。
- 步骤级非零退出：`release_assistant.decide_failures()` 汇总为 Decision=FAIL，报告列出失败项。
- 基线不达标：Gate 判定 FAIL，报告给出 Delta 与阈值；不得用占位轮或截断输出掩盖。
