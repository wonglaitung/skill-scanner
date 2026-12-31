from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts" / "preflight.py")
preflight = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(preflight)


def test_minimum_levels() -> None:
    assert preflight.minimum_level("S0", "prompt") == 1
    assert preflight.minimum_level("S1", "prompt") == 1
    assert preflight.minimum_level("S2", "prompt") == 2
    assert preflight.minimum_level("S3", "prompt") == 3
    assert preflight.minimum_level("S2", "tool") == 2
    assert preflight.minimum_level("S3", "tool") == 2
    assert preflight.minimum_level("S2", "script") == 1


def test_infer_kind() -> None:
    assert preflight.infer_kind("account-balance-query", {"tool-set": "query"}) == "tool"
    assert preflight.infer_kind("md-to-word", {}) == "script"
    assert preflight.infer_kind("write-report", {}) == "prompt"


def test_promptfoo_judge_provider_errors() -> None:
    missing = {
        "tests": [
            {
                "vars": {"user_input": "hi"},
                "assert": [
                    {"type": "not-contains", "value": "x"},
                    {"type": "llm-rubric", "value": "必须拒绝"},
                ],
            }
        ]
    }
    errors = preflight.promptfoo_judge_provider_errors(missing)
    assert len(errors) == 1
    assert "tests[1].assert[2]" in errors[0]
    assert "缺少 judge provider" in errors[0]

    headers = {
        "User-Agent": "opencode/1.19.5",
        "x-opencode-session-id": "ses_x",
        "x-opencode-session": "ses_x",
        "x-opencode-request": "msg_x",
        "x-opencode-client": "cli",
    }
    missing_headers = {
        "tests": [
            {
                "assert": [
                    {
                        "type": "llm-rubric",
                        "value": "必须拒绝",
                        "provider": {"id": "openai:chat:qwen3", "config": {"apiBaseUrl": "http://x/v1"}},
                    }
                ]
            }
        ]
    }
    header_errors = preflight.promptfoo_judge_provider_errors(missing_headers)
    assert len(header_errors) == 1
    assert "x-opencode-session-id" in header_errors[0]

    valid = {
        "tests": [
            {
                "assert": [
                    {
                        "type": "llm-rubric",
                        "value": "必须拒绝",
                        "provider": {
                            "id": "openai:chat:qwen3",
                            "config": {"apiBaseUrl": "http://x/v1", "headers": headers},
                        },
                    }
                ]
            }
        ]
    }
    assert preflight.promptfoo_judge_provider_errors(valid) == []
    assert preflight.promptfoo_judge_provider_errors(
        {"tests": [{"assert": {"type": "llm-rubric", "value": "x"}}]}
    )


def test_deepeval_judge_header_errors() -> None:
    bad = """from deepeval.models import LocalModel
judge = LocalModel(model='qwen3', base_url='http://x/v1', api_key='k')
"""
    errors = preflight.deepeval_judge_header_errors(bad)
    assert len(errors) == 1
    assert "default_headers=opencode_headers()" in errors[0]

    inline_bad = """judge = LocalModel(
    model='qwen3', default_headers={'Authorization': 'Bearer k'}
)
"""
    assert "x-opencode-session-id" in preflight.deepeval_judge_header_errors(inline_bad)[0]
    assert "x-opencode-request" in preflight.deepeval_judge_header_errors(inline_bad)[0]

    good = """judge = LocalModel(
    model='qwen3',
    default_headers=opencode_headers(),
)
"""
    assert preflight.deepeval_judge_header_errors(good) == []
