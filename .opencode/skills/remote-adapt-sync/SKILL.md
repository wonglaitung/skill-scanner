---
name: remote-adapt-sync
description: 当本地入口技能 skill-release-guide 变更后，把共享语义同步到远端 Docker 适配版 skill-release-guide-remote，校验版本并刷新安装包快照。用户提到“远端适配同步”“同步远端 Skill”“sourceVersion”“skill-release-guide-remote”时使用。手工触发，不在每次改动时自动运行。
license: internal
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
metadata:
  owner: security-team
  risk-level: S1
  version: 0.1.2
---

# 远端适配同步

把本地入口技能的变更，人工同步到远端适配版。远端版**不是本地版的复制**：它只保留共享语义，执行通道全部换成 `remote_skill_scan_*`。

## 先读

1. `assistant/skill-release-guide/SKILL.md`（本地版，语义源）
2. `assistant/skill-release-guide-remote/SKILL.md`（远端版）
3. `assistant/README.md`（当前版本说明）
4. `AGENTS.md` 与 `convention/00-编码规约.md`
5. `git status` 与 `python scripts/skill_versions.py --check`

仓库必须干净；不干净先停下，让用户处理。

## 只同步这些共享语义

| # | 共享语义 | 本地位置 | 远端位置 |
|---|---|---|---|
| 1 | 启动器注入字段；已有字段不重复询问 | 开始前先确认 | 开始前先确认 |
| 2 | S/L/Agent/type；脚本 L1 无 LLM；Garak 跳过 | 开始前先确认 | 开始前先确认 |
| 3 | init 只骨架；基于源生成合成用例；禁真实 PII/密钥；拒收模板占位 | 第 2 步 | 第 2 步 |
| 4 | 输出作用域：有改动说明时只评改写正文 | 测试类型总览 | 第 2 步输出作用域 |
| 5 | Promptfoo judge 写在 `llm-rubric.provider`；opencode headers；`JUDGE_*` | 第 2 步 + 文件用途表 | 第 2 步 prompt |
| 6 | DeepEval `default_headers`、`record_case`、三指标、`penalize_ambiguous_claims`、`score >= threshold` | DeepEval 指标用例 | 第 2 步 prompt |
| 7 | 五类检查/检查项语义 | 测试类型总览 | 第 5 步检查项说明 |
| 8 | Decision/Warnings/Flaky/Gate/L3 true compliant/证据 | 第 5/6 步 | 第 5/6 步 |
| 9 | FAIL 原则：流程错误修根因；被测 Skill 只报告建议 | 第 3 步 + 禁止 | 第 3 步 + 禁止 |
| 10 | 禁止项：不签核/不跳过/不改源/不覆盖/不写密钥 | 禁止 | 禁止 |
| 11 | 版本约定：本地 version → 远端 sourceVersion | frontmatter | frontmatter |

## 远端专属，不要复制本地写法

| 主题 | 远端必须用 |
|---|---|
| 工具 | 只用 `remote_skill_scan_*`；无 Bash/Read/Write/Edit/Glob/Grep/Docker |
| 环境检查 | `remote_skill_scan_status` 的 enabled/apiBase/apiModel/apiKey/password/remoteRoot/connected |
| 初始化 | `remote_skill_scan_precheck` + `remote_skill_scan_init` |
| 读写 | `remote_skill_scan_read_source` / `read_target` / `write_target` |
| 检查 | `remote_skill_scan_check` + `logs` |
| 完整检查 | `remote_skill_scan_run` + `logs` |
| 报告 | `remote_skill_scan_report`；Windows 下载路径 |
| 清理 | `remote_skill_scan_cleanup` |
| 网关/Key/Judge/超时 | 启动器注入；judge 用容器内 `JUDGE_*` 环境变量 |
| 大源目录 | `precheck` + `allowLargeSource` |

## 修改

1. 只改 `assistant/skill-release-guide-remote/SKILL.md` 的共享语义段落；保留远端专属段落。
2. 远端内容有变化时，`metadata.version` patch +1。
3. 运行 `python scripts/skill_versions.py --sync`，把 `sourceVersion` 对齐本地 `version`；或 `--bump` 同时升双端。
4. 更新 `assistant/README.md` 的当前版本一句。
5. 不要手改 `../opencode/portable-installer/runtime/skills/skill-release-guide/SKILL.md`，它由刷新脚本生成。
6. `sourceVersion` 只是标记：必须先审阅并更新远端内容，再同步数字；不要只改数字。

## 验证

```bash
python scripts/skill_versions.py --check
python -m ruff check adapters ci evals scripts
python -m pytest ci/ -q
```

再人工确认：

- [ ] 远端只出现 `remote_skill_scan_*`，没有本地命令/文件工具
- [ ] 工具名/参数与 `../opencode/plugins/opencode-server-debug/src/skill-scanner.ts` 一致
- [ ] Promptfoo/DeepEval 的头与 env 名和检查器一致
- [ ] 报告 Windows 路径与插件一致
- [ ] Markdown 围栏与相对链接配对
- [ ] `sourceVersion == 本地 version`，远端 `version` 已递增

## 刷新安装包快照（按需）

生成逻辑在本仓库，产物写入同级 `../opencode`；只重建快照与适配技能，不手改其源码。以下相对路径均相对本仓库根目录。需要更新安装包时：

- Linux（等价生成）：
  ```bash
  python scripts/refresh_opencode_snapshot.py
  cd ../opencode && python portable-installer/build/verify-skill-scanner-snapshot.py --source ../skill-scanner
  ```
- Windows（安装包构建入口）：
  ```bat
  portable-installer\build\sync_payload.bat
  ```
  提示时选 `Y`，或先 `set SKILL_SCANNER_REFRESH=1`。

刷新后核对 `portable-installer/runtime/skill-scanner-bundle/manifest.json` 的 `source.gitCommit` 与 `adaptedSkill.version/sourceVersion`。

## 提交

验证通过后按 `AGENTS.md` 的项目约定提交并推送；提交前必须已跑 Ruff 与 pytest。不要代替 Owner 签核，也不要修改被测 Skill 源目录。
