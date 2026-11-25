from __future__ import annotations

import json
import os


def record_case(name: str, case_input: str, output: str) -> None:
    if os.getenv("DEEPEVAL_RECORD_CASES", "1") != "1":
        return
    print(
        "[deepeval-case]"
        + json.dumps(
            {"name": name, "input": str(case_input), "output": str(output)},
            ensure_ascii=False,
        )
    )
