# 离线 Semgrep 规则包

本目录存放从 Semgrep Registry 导出的固定规则包，供内网/离线环境使用，运行时不再访问 `semgrep.dev`：

- `rules/python.yml`
- `rules/javascript.yml`
- `rules/owasp-top-ten.yml`
- `rules/MANIFEST.json`：来源、抓取日期、字节数、规则数、SHA256

## 使用方式

- 检查镜像会把本目录复制到 `/opt/semgrep-rules`，并设置 `SEMGREP_RULES_DIR=/opt/semgrep-rules`。
- 宿主机直接运行时，`manual_check.py` 与 `ci/run_sast.sh` 会优先读取 `SEMGREP_RULES_DIR`，未设置时回退到本目录。
- 不再使用 `--config p/python` / `p/owasp-top-ten` 访问在线 Registry；同步规则时先更新源包，再更新 `MANIFEST.json` 并重新构建镜像。

## 更新规则

联网环境下载（完成后必须更新 `MANIFEST.json` 并提交评审）：

```bash
curl -fsSL https://semgrep.dev/c/p/python -o evals/semgrep/rules/python.yml
curl -fsSL https://semgrep.dev/c/p/javascript -o evals/semgrep/rules/javascript.yml
curl -fsSL https://semgrep.dev/c/p/owasp-top-ten -o evals/semgrep/rules/owasp-top-ten.yml
```

规则包只作为离线扫描基线；也可在内网追加自有规则文件到 `rules/`，需保证 YAML 通过 `semgrep --validate`。
