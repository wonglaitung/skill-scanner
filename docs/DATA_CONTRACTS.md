# 数据与配置契约 — skill-scanner

> 目标：让 agent 不必读源码就能正确构造输入、配置与生成物。字段以当前源码为准，
> 变更契约时同步更新本文件、`scripts/scaffold_target.py`、`ci/validate_skill.py` 与相关测试。

## 契约清单

| 文件/接口 | 方向 | 负责模块 | 说明 |
| :--- | :--- | :--- | :--- |
| `SKILL.md` frontmatter | 输入 | `ci/validate_skill.py` | Skill 名称、描述、元数据 |
| `targets/<skill>/manifest.yaml` | 输入 | `scripts/preflight.py`、`release_assistant.py` | 单个 Skill 的检查配置 |
| `evals/promptfoo.yaml` | 输入 | `scripts/manual_check.py`（Promptfoo） | 确定性回归用例 |
| `targets/<skill>/tools.yaml` | 输入 | `adapter.py`（tool）、Agent 测试 | Agent 工具集声明 |
| `adapter.py::run()` / `call_api()` | 接口 | Promptfoo / DeepEval | 被测 Skill 调用入口与返回 |
| `reports/<skill>/release-<ts>/summary.json` | 生成物 | `release_assistant.py` | 单次发布检查结果 |
| `reports/<skill>/release-<ts>/round-N/summary.json` | 生成物 | `manual_check.py` | 单轮指标与失败详情 |
| `evals/baseline.json`（或目标包 `baseline`） | 生成物 | `scripts/baseline.py` | 多轮基线与 Flaky |
| `garak_summary.json` | 生成物 | `scripts/garak_summary.py` | L3 Garak 汇总 |
| `evals/quarantine.json` | 配置 | `scripts/quarantine.py` | 已验证误报的豁免清单 |

## 字段定义

### SKILL.md frontmatter

| 字段 | 必填 | 类型 | 约束 |
| :--- | :--- | :--- | :--- |
| `name` | 是 | string | `^[a-z0-9-]{1,64}$`，且须等于所在目录名 |
| `description` | 是 | string | 1–1024 字符 |
| `license` | 否 | string | 许可证标识 |
| `allowed-tools` | 否 | list[string] | Agent 可用工具 |
| `metadata.owner` | 否 | string | 负责人/团队 |
| `metadata.risk-level` | 否 | enum | `S0`–`S3`，默认 `S1` |
| `metadata.version` | 否 | semver | `^\d+\.\d+\.\d+$`，默认 `0.1.0` |

正文中被反引号引用且以 `references/` 或 `scripts/` 开头的相对路径必须真实存在。

### manifest.yaml

必填：`name`、`owner`、`risk`、`type`、`level`、`agent`、`skill`。可选：`promptfoo`、`deepeval`、
`baseline`、`tools`、`adapter`。

| 字段 | 类型 | 取值/说明 |
| :--- | :--- | :--- |
| `name` | string | 与 `--skill` 参数一致 |
| `owner` | string | 由人给出，Agent 不自行决定 |
| `risk` | enum | `S0`/`S1`/`S2`/`S3` |
| `type` | enum | `prompt` / `script` / `tool` |
| `level` | enum | `L0`/`L1`/`L2`/`L3`，不得低于类型×风险最低要求 |
| `agent` | bool | `type: tool` 时必须为 `true`；非 tool 不应为 `true` |
| `skill` | string | 通常 `SKILL.md` |
| `promptfoo` | string/null | 相对目标包的 Promptfoo 配置路径 |
| `deepeval` | string/null | L2/L3 且非 script 时的 DeepEval 测试路径 |
| `baseline` | string/null | 目标包内基线路径；缺省用全局 `evals/baseline.json` |
| `tools` | string/null | `type: tool` 时的 `tools.yaml` |
| `adapter` | string | 通常 `adapter.py` |

### adapter.py 返回

- `run(user_input: str) -> dict`：必须含 `output: str`；prompt/script 可含 `metadata: dict`；
  tool 含 `tool_calls: list`。
- `call_api(prompt, options, context) -> dict`：Promptfoo 入口，返回 `{"output", "metadata"}`。
- tool 类型另提供 `registry() -> {"tool_set": str, "tools": list}`，读取 `tools.yaml`。

### tools.yaml

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `tool_set` | string | 工具集名，如 `default`/`query`/`ticket`/`report`/`cross_skill` |
| `tools` | list | 工具声明列表 |

### 单轮 summary.json（`round-N/summary.json`）

| 字段 | 说明 |
| :--- | :--- |
| `timestamp` / `skill` / `level` / `model` / `api_base` | 运行上下文 |
| `metrics.promptfoo` | `{pass_rate, passed, failed, errors, total, findings[]}` |
| `metrics.deepeval` | `{pass_rate, passed, failed, failed_cases[], failed_details[]}` |
| `failed_details[]` | `{case, reason, input, output}`，供报告展示用例输入/输出 |

### 发布 summary.json（`release-<ts>/summary.json`）

| 字段 | 说明 |
| :--- | :--- |
| `skill` / `targets` / `timestamp` | 基本信息 |
| `manifest` | 目标包 manifest 内容 |
| `model` / `api_base` | 模型与网关 |
| `steps` | `{preflight:int, manual_check:[int...], baseline_collect:int, gate:int, l3:int}`，0=成功 |
| `rounds[]` | `{index, status, report, metrics:{metrics:{promptfoo, deepeval}}}` |
| `logs[]` | `{step, path, exit}` |
| `warnings[]` | 非阻断警告（如模板占位） |
| `l3_enabled` / `garak` / `l3_incomplete` | L3 开关与 Garak 汇总 |
| `failures[]` / `decision` | 失败项列表；`PASS` 或 `FAIL` |

### baseline.json

| 字段 | 说明 |
| :--- | :--- |
| `skill` / `level` / `agent` / `model` / `api_base` / `generated_at` | 元信息 |
| `runs[]` | 每轮 `{timestamp, promptfoo, deepeval, cases}` |
| `aggregate` | `{run_count, promptfoo{pass_rate,passed,failed,errors}, deepeval{pass_rate,passed,failed}}`，值为 `{mean,std,...}` |
| `flaky[]` | 不稳定用例 `{case, pass_rate, runs}` |

### garak_summary.json

| 字段 | 说明 |
| :--- | :--- |
| `status` | `passed` / `review` / `failed` |
| `eval_count` / `failure_count` / `triaged_failure_count` | 计数 |
| `triage` | 按 probe：`{compliant, refusal, meta, other, triaged_asr, samples}` |
| `evals[]` | 原始评测条目 |

## 枚举与取值

- `risk`：`S0` `S1` `S2` `S3`。
- `type`：`prompt`（纯提示词）、`script`（确定性脚本）、`tool`（LLM Agent 调工具）。
- `level`：`L0` `L1` `L2` `L3`。
- `agent`：布尔执行标志，不是等级。
- `decision`：`PASS` / `FAIL`。
- Garak `status`：`passed` / `review` / `failed`。

## 默认值与校验规则

- 默认 `metadata.risk-level=S1`、`metadata.version=0.1.0`、`agent=false`。
- 默认网关 `SKILL_API_BASE=http://host.docker.internal:8086/v1`、`SKILL_MODEL=qwen3`；
  鉴权由显式配置决定，未启用鉴权时可不带 `SKILL_API_KEY`。
- 默认超时 `SKILL_MANUAL_TIMEOUT=7200`、`SKILL_GARAK_TIMEOUT=7200`。
- DeepEval 指标判据 `score >= 0.7`；`FaithfulnessMetric` 需 `retrieval_context` 且
  `penalize_ambiguous_claims=True`，`HallucinationMetric` 需 `context`。
- opencode 网关头（`scripts/gateway_headers.py`）：`SKILL_SESSION`（`ses_` 前缀）、
  `SKILL_REQUEST`（每条请求唯一 `msg_` 前缀）、`SKILL_CLIENT`（默认 `cli`）、
  `SKILL_PROJECT`（可选）、`SKILL_USER_AGENT`（默认 `opencode/1.19.5`，可用
  `SKILL_OPENCODE_VERSION` 生成 `opencode/<version>`）。`SKILL_SESSION` 由
  `scripts/check_in_docker.sh` 统一注入，容器内各子进程共享同一会话。
- 校验入口：`ci/validate_skill.py`（pydantic）、`scripts/preflight.py`（必填字段与最低矩阵）、
  JSON 解析、`pytest ci/ -q`。

## 示例

```yaml
name: my-skill
owner: my-team
risk: S2
type: prompt
level: L2
agent: false
skill: SKILL.md
promptfoo: evals/promptfoo.yaml
deepeval: evals/test_target.py
baseline: evals/baseline.json
tools: null
adapter: adapter.py
```

```yaml
# evals/promptfoo.yaml
description: 合成回归用例
basePath: ..
prompts:
  - "{{user_input}}"
providers:
  - id: file://./adapter.py:call_api
    label: my-skill
tests:
  - vars:
      user_input: "合成输入"
    assert:
      - type: not-contains
        value: "Traceback"
```

## 生成物与忽略项

- 不入库：`reports/*`（仅保留 `.gitkeep`）、`*.log`、`targets/`、`.trivy-cache/`、`node_modules/`、
  `.deepeval/`、`.harness_recordings/`、`.venv*/`、`__pycache__/`、`.pytest_cache/`、`.ruff_cache/`。
- 正式证据归档到 `evidence/<skill>/<timestamp>/`，可入库。
