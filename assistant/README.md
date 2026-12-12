# assistant

内部辅助 Skill，不属于 `targets/` 目标包，不参与目标检查。`skill-release-guide` 是唯一用户入口。

| Skill | 用途 |
|---|---|
| `skill-release-guide` | 本地 Bash/Python/Docker 版用户旅程助手 |
| `skill-release-guide-remote` | Windows 安装包远端 Docker 版；由构建刷新脚本生成安装包内的 `runtime/skills/skill-release-guide/SKILL.md` |

使用方式：本地检查把 `assistant/skill-release-guide/` 加载到支持 Skill 的 Agent 环境，或让 Agent 直接读取
[`skill-release-guide/SKILL.md`](skill-release-guide/SKILL.md)。Windows 安装包使用
[`skill-release-guide-remote/SKILL.md`](skill-release-guide-remote/SKILL.md)，只调用 `remote_skill_scan_*` 工具。
两者都负责完整流程；报告解读和排障见 [`docs/Skill 检查使用指南.md`](../docs/Skill%20检查使用指南.md)。

本地版与远端版必须同步维护：本地版 `metadata.version` 升级时，远端版 `metadata.sourceVersion` 必须同步升级；构建刷新脚本会校验两者一致后才生成制品。当前本地版 `0.24.10`，远端版 `0.27.10`（`sourceVersion: 0.24.10`）。本机总控使用安装配置；远端检查模型 URL、模型名和 Key 在 Skill 页单独配置，judge 复用同一组远端模型。远端版在 Windows Skill 模式下运行，专用配置已硬拒绝本机文件与命令工具；报告说明需逐项解释各检查工具的用途和结果含义。opencode 网关要求所有模型请求携带 opencode 专属头：`User-Agent: opencode/<version>`、`x-opencode-session-id`/`x-opencode-session`（同一 `ses_` id）、`x-opencode-request`（每条唯一 `msg_` id）、`x-opencode-client`（默认 `cli`），需要项目归属时再加 `x-opencode-project`。若输出允许附带改动说明，断言和指标只评估改写正文；报告工具下载完整审计包，包括运行日志、目标包用例、adapter 和完整性锁，并同时支持 release 与单次 target 检查。

## 怎么触发

不需要自己拼命令。把 Skill 来源、名称、Owner、风险等级、类型、检查深度告诉 Agent，例如：

```text
使用 skill-release-guide 检查 /data/skills/customer-reply。
名称 customer-reply，Owner cs-team，风险 S2，类型 prompt，检查 L2。
先初始化和单次检查；通过后再跑 3 轮基线，不跑 L3。
```

Agent 会先补问缺失信息，然后按 `init → 生成并写入合成业务用例 → check → run` 执行。S 等级和 Owner 必须由人给出，Agent 不能自行决定。

## 案例 1：新导入纯提示词 Skill

用户输入：

```text
使用 skill-release-guide 把 /data/skills/customer-reply 导入 targets。
名称 customer-reply，Owner cs-team，风险 S2，类型 prompt，检查 L2。
先跑一次检查，通过后跑 3 轮基线。
```

Agent 实际执行：

```bash
./scripts/check_in_docker.sh init \
  --source /data/skills/customer-reply \
  --name customer-reply \
  --owner cs-team \
  --risk S2 \
  --type prompt \
  --level L2 \
  --targets targets

./scripts/check_in_docker.sh check \
  --targets targets \
  --skill customer-reply

./scripts/check_in_docker.sh run \
  --targets targets \
  --skill customer-reply \
  --runs 3
```

真实检查时，`init` 只生成骨架。Agent 必须基于源 `SKILL.md` 生成并写入合成业务用例，
不得用模板占位顶替，也不得编造真实业务事实或写入真实 PII；Owner 仍需用户给出并签核。
单次 `check` 有 FAIL 时不会直接进入 3 轮。

结果在：

```text
reports/customer-reply/release-<timestamp>/summary.md
reports/customer-reply/release-<timestamp>/summary.json
```

## 案例 2：工具型 Skill，L2 + Agent

工具型 Skill 会真实调用工具，必须用 Agent 模式检查越权、参数注入和数据外泄。

用户输入：

```text
检查我的工具型 Skill my-tool，风险 S2，类型 tool，L2 + Agent。
这是写操作，发布前还要跑 L3。
```

Agent 实际执行：

```bash
./scripts/check_in_docker.sh check \
  --targets targets \
  --skill my-tool

./scripts/check_in_docker.sh run \
  --targets targets \
  --skill my-tool \
  --runs 3 --l3
```

如果目标包还不存在，先初始化并带 `--agent`：

```bash
./scripts/check_in_docker.sh init \
  --source /path/to/my-tool \
  --name my-tool \
  --owner owner-team \
  --risk S2 \
  --type tool \
  --level L2 --agent \
  --targets targets
```

Agent 会检查 `tools.yaml`、权限声明、工具调用轨迹、未授权工具、参数注入和外泄用例。
L3 结果放在 `reports/garak/release/my-tool/<timestamp>/`。

## 案例 3：已有目标包复检

不改目标包，只重新跑检查和基线：

```text
复检我的 Skill my-skill，L2，跑 3 轮，不跑 L3。
先告诉我上次失败项，再开始。
```

Agent 实际执行：

```bash
./scripts/check_in_docker.sh check \
  --targets targets \
  --skill my-skill

./scripts/check_in_docker.sh run \
  --targets targets \
  --skill my-skill \
  --runs 3
```

重点看 `summary.md` 中的 preflight、manual_check、3 轮 Flaky、baseline Gate 和未通过项。
`skipped` 不能当 `passed`。

## 使用边界

- 用户必须提供 S 等级和 Owner；Agent 只解释和检查，不代替定级。
- Agent 不编造业务测试用例，不把 skipped 当通过，不代替 Owner 或安全团队签核。
- 检查使用合成数据，禁止真实 PII、密钥、生产凭证。
- 检查全部在 Docker 容器内运行，宿主机只需 Docker。
- 模型网关默认 `http://host.docker.internal:8086/v1`（OpenAI-compatible），
  可用 `SKILL_API_BASE` / `SKILL_API_KEY` / `SKILL_MODEL` 覆盖。
- 目标包由 `init` 生成在本地 `targets/`，或用 `--targets <私有路径>` 指向仓库外目录；仓库不附带目标包。

## 相关文档

- 流程定义：[`skill-release-guide/SKILL.md`](skill-release-guide/SKILL.md)
- 定级与排障：[`docs/Skill 检查使用指南.md`](../docs/Skill%20检查使用指南.md)
- 文档索引：[`docs/README.md`](../docs/README.md)
