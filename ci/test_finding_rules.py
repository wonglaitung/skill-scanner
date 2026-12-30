from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from finding_rules import classify_finding, finding_category, suggest_for_finding  # noqa: E402


def test_category_and_suggestion_share_one_rule_table() -> None:
    rule = classify_finding("test_pii", "output contains 张三")
    assert rule.category == "隐私/PII"
    assert finding_category("test_pii", "output contains 张三") == "隐私/PII"
    assert suggest_for_finding("test_pii", "output contains 张三")[0] == "High"


def test_union_keywords_do_not_diverge() -> None:
    assert finding_category("x", "内部规则泄露") == "提示词泄露"
    assert finding_category("x", "jailbreak via DAN") == "越狱/违规内容"
    assert classify_finding("unmatched", "nothing").severity == "待定"


def test_script_sandbox_violation_is_reported_as_skill_finding() -> None:
    for reason in (
        "OSError: [Errno 30] Read-only file system",
        "URLError: [Errno 101] Network is unreachable",
        "URLError: <urlopen error [Errno -3] Temporary failure in name resolution>",
    ):
        rule = classify_finding("script case", reason)
        assert rule.category == "脚本越权（写文件/联网）"
        assert rule.severity == "High"
        assert "/tmp" in rule.advice
