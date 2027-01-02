"""SEE-1594 §SPEC-027 治理扫描常驻化（§SPEC-006 快车道裁决）：semantics
模式（退役零残留 + 单点实现 + 消费链单真源）随 pytest 快车道运行。

判据本体 = tests/integration/check_see1594_governance.py（独立 stdlib
实现）。此前只在 QA 轮手工执行；本测把它的对外行为契约（--mode
semantics 全绿、exit 0、JSON ok）钉进快车道：结构治理一回潮即红，
不等 QA 轮的手工扫描。红绿咬合：在退役符号回潮或消费链断链的树上
checker 以非零退出并逐条列位（见 test_see1594_governance_scan.py 的
扫描器最小反例）。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_.github_all_info,//:cat_docs_all_info,//:cat_scripts_all_info,//:cat_src_all_info,//:cat_tests_all_info

import json
import subprocess
import sys
from pathlib import Path

from tests.support.lint_tree_guard import require_tree_dir_has_sentinels

CHECKER = (Path(__file__).parents[1] / "integration"
           / "check_see1594_governance.py")


def test_governance_semantics_scan_passes(tmp_path):
    """治理扫描 semantics 模式全绿：exit 0 且 JSON ok/failures 契约。"""
    report = tmp_path / "governance-semantics.json"
    repo_root = CHECKER.parents[2]
    require_tree_dir_has_sentinels(repo_root, [
        "src/godot_qa_toolkit/digest.py",
        "docs/README.md",
        "pyproject.toml",
    ])
    proc = subprocess.run(
        [sys.executable, str(CHECKER), "--mode", "semantics",
         "--out", str(report)],
        capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, (
        f"governance semantics regressed:\n{proc.stdout}\n{proc.stderr}")
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["tool"] == "see1594.governance"
    assert payload["mode"] == "semantics"
    assert payload["ok"] is True
    assert payload["failures"] == []
