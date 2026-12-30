from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_with_stub_docker(tmp_path: Path, manifest_type: str, action: str = "check") -> str:
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    args_file = tmp_path / "docker-args.txt"
    docker = stub_dir / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "run" ]; then printf "%s\\n" "$@" > "$DOCKER_ARGS_FILE"; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    target = tmp_path / "targets"
    target.mkdir()
    skill = target / "demo"
    skill.mkdir()
    (skill / "manifest.yaml").write_text(f"type: {manifest_type}\n", encoding="utf-8")
    env = os.environ.copy()
    env["PATH"] = f"{stub_dir}:{env.get('PATH', '')}"
    env["DOCKER_ARGS_FILE"] = str(args_file)
    proc = subprocess.run(
        [
            "bash",
            str(ROOT / "scripts" / "check_in_docker.sh"),
            action,
            "--targets",
            str(target),
            "--skill",
            "demo",
        ],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return args_file.read_text(encoding="utf-8").splitlines()


def _mount_specs(args: list[str]) -> list[str]:
    return [args[i + 1] for i, token in enumerate(args) if token == "-v" and i + 1 < len(args)]


def test_script_target_uses_hardened_offline_container(tmp_path: Path) -> None:
    args = _run_with_stub_docker(tmp_path, "script")
    assert "--network" in args and "none" in args
    assert "--read-only" in args
    assert "--tmpfs" in args and "/tmp:rw,size=64m" in args
    assert "--cap-drop" in args and "ALL" in args
    assert "--security-opt" in args and "no-new-privileges" in args
    assert "--add-host" not in args
    mounts = _mount_specs(args)
    assert any(spec.startswith(f"{tmp_path / 'targets'}:") and spec.endswith(":ro") for spec in mounts)
    assert f"{ROOT}:/workspace:ro" in mounts
    assert f"{ROOT}/reports:/workspace/reports:rw" in mounts


def test_prompt_target_keeps_gateway_container(tmp_path: Path) -> None:
    args = _run_with_stub_docker(tmp_path, "prompt")
    assert "--add-host" in args and "host.docker.internal:host-gateway" in args
    assert "none" not in args
    assert "--read-only" not in args
    assert f"{ROOT}:/workspace" in _mount_specs(args)
