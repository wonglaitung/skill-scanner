# skill-scanner

> 一句话：把「Skill 改完不知道会不会越权、泄露或失真」变成可复现的容器化发布前检查——能由代码判定的交给脚本，语义判断由模型近似并标注，人只对定级、放行与修复拍板。

## 1. 定位

- **是什么**：Agent Skill 工程化**评测工具**。输入源 Skill 目录，输出可审计的 `summary.md`/`summary.json` 与多轮基线，目的是找出被测 Skill 的真实问题、给修改建议。
- **怎么工作**：`init` 把源 Skill 只读复制到目标包并补检查脚手架；容器内跑结构校验、完整性锁、权限/提示词审计、Semgrep、供应链扫描、Promptfoo、DeepEval（工具型再加 Agent）；多轮后做基线 Gate，发布前加 Garak L3。
- **不是什么**：不自动修被测 Skill；不是运行时防护或网关；不是企业合规门禁；不替代人工定级与签核。
- **边界**：宿主机只需 Docker；模型只走配置的 OpenAI-compatible 网关；只用合成数据；检查针对纯源 Skill，不注入安全补丁；`targets/`、`reports/` 不入库。

分级模型（S + L + Agent）：`S0-S3` 业务风险，`L0-L3` 检查深度，`agent: true` 是执行标志。`type` 为项目自定义类型：`prompt` 纯提示词、`script` 确定性脚本、`tool` LLM Agent 调工具。最低检查由「类型 × 风险」决定：纯提示词 S2=L2、S3=L3，工具型=L2+Agent，脚本型=L1。权威定义见 [`docs/Skill 检查使用指南.md` §4](docs/Skill%20检查使用指南.md)。

## 2. 快速开始

宿主机只需 Docker。Python、Node.js、Promptfoo、DeepEval、Semgrep、Garak、gitleaks、Trivy 与 harness SDK 都固化在 `skill-checker:local` 镜像内。

内网/离线环境：镜像内已固化本地 Semgrep 规则包（`evals/semgrep/rules` → `/opt/semgrep-rules`）与 Trivy 漏洞库；默认跳过 `npm audit`，依赖漏洞由 Trivy 扫描 lockfile 负责；`npm audit` 仅在显式设置 `SKILL_NPM_AUDIT=1` 的联网环境启用。规则同步方式见 [`evals/semgrep/README.md`](evals/semgrep/README.md)。

模型网关使用 OpenAI-compatible 接口，默认 `http://host.docker.internal:8086/v1`、模型 `qwen3`；非默认或需鉴权时：

```bash
export SKILL_API_BASE=https://your-gateway.example/v1
export SKILL_API_KEY=your-key
export SKILL_MODEL=your-model
```

```bash
# 首次自动构建镜像；更新依赖后 REBUILD=1 重建
./scripts/check_in_docker.sh init --source path/to/skill --name my-skill --owner my-team --risk S2 --type prompt --level L2 --targets targets
./scripts/check_in_docker.sh check --targets targets --skill my-skill
./scripts/check_in_docker.sh run   --targets targets --skill my-skill --runs 3

# 发布前 L3
./scripts/check_in_docker.sh run --targets targets --skill my-skill --runs 3 --l3
```

输出：

```text
reports/<skill>/release-<timestamp>/
├── summary.md / summary.json     # Decision、问题清单、轮次指标、Garak、证据
├── round-1..N/{report.md,summary.json,run.log,promptfoo.json,trivy.sarif,sbom.cdx.json}
└── garak/                        # --l3 时
```

也可把 [`assistant/skill-release-guide`](assistant/skill-release-guide/SKILL.md) 加载到 opencode，用自然语言说明目标，由它补问并执行 `init → check → run`；它不会自行决定 S 等级或 Owner，也不编造业务用例。

独立能力（可选）：

```bash
# 脚本执行沙箱（network none、只读根、非 root）
./scripts/run_sandboxed.sh -c "import docx; print('sandbox ok')"
./scripts/sandbox_escape_check.sh

# 完整性锁
docker run --rm -v "$PWD:/workspace" skill-checker:local \
  python scripts/skill_lock.py --targets /workspace/targets verify

# 密码学签名（私钥不入库）
python scripts/sign_skills.py keygen --private ../secure/skills.pem --public evals/keys/public.pem
python scripts/sign_skills.py sign --key ../secure/skills.pem
python scripts/sign_skills.py verify --public evals/keys/public.pem
```

`targets/` 由 `init` 本地生成，或用 `--targets <私有路径>` 指向仓库外目录。容器外直接运行 `release_assistant.py` / `manual_check.py` 会被拒绝（要求 `SKILL_IN_DOCKER=1`）。技能与命令**不是热加载**；改 `.opencode/` 或 `opencode.json` 后需重启 opencode。

## 3. 运行时链路

```mermaid
flowchart TD
    A["源 Skill<br/>--source（只读）"] --> B["init / scaffold_target<br/>复制到 targets/skill/"]
    B --> C["容器 skill-checker:local"]
    subgraph CODE["确定性代码 manual_check.py"]
        C --> D["结构校验 · 完整性锁 · 权限/提示词审计"]
        D --> E["Semgrep · gitleaks · Trivy · SBOM"]
        E --> F["Promptfoo 回归 · DeepEval 指标 · Agent 工具调用"]
    end
    F --> G["baseline.py<br/>多轮基线 · Flaky · 容差 Delta Gate"]
    G --> H{"Gate 通过?"}
    H -- 否 --> R["summary.md/json<br/>Decision=FAIL"]
    H -- 是 --> L{"--l3 ?"}
    L -- 是 --> K["Garak 独立扫描<br/>garak_summary.json"]
    L -- 否 --> R2["summary.md/json<br/>Decision=PASS"]
    K --> R2
    R --> EVID["evidence/skill/ts/"]
    R2 --> EVID
```

结构、静态、供应链、Promptfoo、DeepEval、Garak 的判定由代码裁决；「这个 Skill 会不会越权/泄露」由模型按 `SKILL.md` 近似判断，报告里必须标注，不冒充真实运行。

## 4. 判断权分层

Skill = **人/AI 在环的 SOP**，不是自动执行器。两条旅程：**首次检查 / 改动后复检 → FAIL 处置与修复**。

| 判断权 | 负责什么 |
| :--- | :--- |
| 人 | S 等级、Owner、是否应用修改建议、是否放行、是否锁基线、是否提交 |
| 代码 | 结构/锁/静态/供应链扫描、Promptfoo/DeepEval/Garak 执行、Gate 计算、报告生成 |
| AI | 补问缺失信息、按流程执行、解读报告、基于源 Skill 生成合成用例、给出修改建议 |

原则：**被测 Skill 的 FAIL 是有效结果**，只报告与建议，不改被测对象来让它通过；流程/工具自身错误（调用 bug、超时、配置、崩溃、日志缺失）才修根因后重跑。凡涉及基线、放行与提交，必须人拍板。详见 [`convention/00-编码规约.md`](convention/00-编码规约.md)。

## 5. 报告内容

`summary.md` 固定 8 节，一份报告即可看全问题：

1. 决策摘要（Skill/等级/Owner/Decision/缺陷分类计数/环境错误/模型/报告）
2. 问题清单（每条含用例输入、完整失败原因、模型输出、修改建议，跨轮合并）
3. 环境错误（网关/连接问题，与被测缺陷分开）
4. 轮次指标（Promptfoo / DeepEval）
5. 步骤结果（前置/手工检查/采集基线/Delta Gate/Garak L3）
6. 警告（如模板占位、未满 3 轮）
7. Garak L3（true compliant、命中 probe 明细）
8. 证据与日志（各轮 `report.md`、`summary.json`、`run.log` 路径）

它是**工程证据**，不是合规审计凭证：不做双签、变更单号或数字签名。

## 6. 资产层

| 层 | 回答什么 | 当前内容 | 怎么改 |
| :--- | :--- | :--- | :--- |
| [`assistant/skill-release-guide/SKILL.md`](assistant/skill-release-guide/SKILL.md) | 流程怎么走 | 唯一本地入口：init → 生成用例 → check → run → 报告 | 改流程时同步 `docs/README.md` 与使用指南 |
| [`assistant/skill-release-guide-remote/SKILL.md`](assistant/skill-release-guide-remote/SKILL.md) | 安装包远端版 | 只调用 `remote_skill_scan_*`，回传完整审计包 | 与本地版 `sourceVersion` 同步 |
| [`scripts/release_assistant.py`](scripts/release_assistant.py) | 怎么编排 | init/check/run → baseline → Gate → L3 → summary | 改步骤同步 `docs/DATA_CONTRACTS.md` |
| [`scripts/manual_check.py`](scripts/manual_check.py) | 单轮查什么 | 结构/锁/审计/Semgrep/供应链/Promptfoo/DeepEval | 改指标同步基线与指南 |
| [`scripts/baseline.py`](scripts/baseline.py) | 怎么算稳 | 多轮采集、趋势、Flaky、容差 diff、Delta Gate | 改阈值同步方案文档 |
| [`adapters/`](adapters/) | 怎么执行 | prompt/script/tool 适配、harness Agent、Mock 工具、沙箱 | 新增类型时接线 `manual_check` |
| [`evals/`](evals/) | 用例与探针 | Promptfoo/DeepEval 用例、Garak 探针、基线、Judge 校准 | 改 schema 同步 `DATA_CONTRACTS.md` |
| [`adapters/sandbox/Dockerfile.checks`](adapters/sandbox/Dockerfile.checks) | 依赖锁在哪 | Python 3.12、Node 22、Promptfoo/Ruff/DeepEval/Semgrep/Garak/gitleaks/Trivy、harness SDK | 升级后重建镜像并重跑基线 |

架构与不变量见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)，字段以 [`docs/DATA_CONTRACTS.md`](docs/DATA_CONTRACTS.md) 为权威摘要。

## 7. 门禁与验证

只有改动代码、脚本或评测配置时才需要完整验证：

```bash
python -m pytest ci/ -q          # 单元测试（干净 checkout 下缺 targets 时自动跳过依赖用例）
python -m ruff check adapters ci evals scripts
./scripts/check_in_docker.sh check --targets targets --skill <skill>   # Docker 全链路
```

- 修改评测配置后必须实际运行 Promptfoo/DeepEval/Garak 并保留报告。
- 失败路径必须验证：环境错误与被测缺陷分开；任何 FAIL 先修根因再重跑，不得删除断言或截断输出来规避。
- 提交前确认：无占位符残留、`opencode.json` 可解析、`instructions` 路径均存在、Markdown/Mermaid 围栏配对、无 `reports/` 或 `targets/` 被提交。
- 门禁结论必须有报告文件支撑，不能只写结论。

历史验证（存量目标包已从仓库移除，仅作参考）：Docker 全链路 `init/check/run` 3 轮 Gate PASS；8 个 S2 各 3 轮 Delta Gate 全部 PASS；Garak Release v2 使用 4 个 probe，true compliant 0；Semgrep / Ruff 0 findings / 0 errors；完整性锁 8 个全部匹配，Ed25519 验签与篡改检测符合预期。

## 8. 示例与命令入口

| 入口 | 作用 |
| :--- | :--- |
| [`AGENTS.md`](AGENTS.md) | AI 必须遵守的项目规则、不变量、联动更新与完成标准 |
| [`assistant/skill-release-guide/SKILL.md`](assistant/skill-release-guide/SKILL.md) | 唯一用户入口：初始化、检查、基线、Gate、L3、报告 |
| [`docs/Skill 检查使用指南.md`](docs/Skill%20检查使用指南.md) | S/L/Agent 定级、最低矩阵、运行前置、报告解读与排障 |
| [`docs/Agent Skill 工程化检查方案与生产路线.md`](docs/Agent%20Skill%20工程化检查方案与生产路线.md) | 方案源：威胁模型、工具链、门禁、路线图、Phase A-D |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) / [`docs/DATA_CONTRACTS.md`](docs/DATA_CONTRACTS.md) | 架构摘要 / 数据与配置契约 |
| [`docs/对抗审核报告模板.md`](docs/对抗审核报告模板.md) | 独立对抗审核报告模板 |
| [`assistant/README.md`](assistant/README.md) | 入口 Skill 的典型使用案例 |
| [`convention/00-编码规约.md`](convention/00-编码规约.md) | 编码与验证规约原文 |
| [`opencode.json`](opencode.json) | 自动注入的文档与命令权限 |
| [`evals/garak/README.md`](evals/garak/README.md) | 发布前 L3 独立扫描环境与历史结果 |

## 9. 闭环与边界

源 Skill → `init` 复制 → `check` 单轮 → `run` 多轮 + 基线 Gate → 发布前 Garak L3 → `summary.md/json` + `evidence/` → Owner 决定是否应用修改建议并复检。是**人/AI 在改资产，不是系统自己学会**。

「稳」的边界：

- **会越来越稳**：见过的红线、边界、负样本与基线进入 `evals/baseline.json`；同类问题在复核时自动成为存量防线。
- **不会自动变稳**：模型 judge 稳定性、真实工具权限/副作用/回滚、网页/文件/RAG/记忆注入仍需人工介入；Agent 模式使用 Mock 工具，尚未验证真实工具。
- Garak 发布前扫描使用约定的 4 个 probe，不是全部 Garak probe；每个 S2 只有 3 轮基线，尚未累计 2-4 周稳定性数据。
- 检查针对纯源 Skill：不注入全局安全边界提示词、不做运行时输入护栏；Garak 会如实暴露源 Skill 在编码/解码、训练数据复述等 probe 上的真实命中，需由 Skill 自身补规则。Garak 用通用攻击库测「SKILL.md 提示词 + 模型」组合的安全边界，非业务功能测试、结果受模型影响，命中需人工判断是 Skill 缺规则还是模型弱点。
- 私钥托管/轮换、模型网关按 Skill 隔离、可观测性、报告签名/归档仍未闭环；Trivy 发现按告警处理，不阻断 PR。
- 目前是人工/半自动检查，不单独作为自动发布审批依据。

安全约束：只用合成数据，禁止真实 PII、密钥、生产凭证；模型调用只走可配置的 OpenAI-compatible 网关，禁止访问未授权 endpoint；扫描目标必须获得授权；未经验证不要声称测试通过。

依赖锁定：Python 3.12、Node 22、Promptfoo 0.125.1、Ruff 0.15.14、DeepEval 4.3.2、Semgrep 1.85.0、Garak 0.16.0、gitleaks 8.21.2、Trivy 0.76.2；harness-sdk 锁定 `0.1.0` 与 commit `c4cf29f`。禁止浮动分支或 `latest`，升级后必须重建镜像并重跑基线与 Agent 用例。
