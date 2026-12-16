"""SEE-1756 §SPEC-021：OPS_VERSION 与 CERT_SCHEMA 各升一版，stderr 一次性
失效披露 + 文档写明一次性成本与切换窗口。

钉死的语义：
- 新值不等于 see1550/6 与 killer-cert/4（旧行为基线的档位）；
- 键/证书版本变更后的首次运行：resume v2 manifest 信封不匹配 → stderr
  具名 "full rerun" 一次性披露（诚实降级 ≠ 静默吞）；
- docs：contracts 与 runbook 的同一段写明 full rerun 与「只能在两轮
  Harden 之间切换」。
"""

import sys
from pathlib import Path
import subprocess

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.identity import CERT_SCHEMA
from godot_qa_toolkit.mutation.ops import OPS_VERSION
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2

REPO = Path(__file__).resolve().parents[2]


class TestVersionBump:
    def test_ops_version_new_value(self):
        assert OPS_VERSION != "see1550/6"
        assert OPS_VERSION == "see1756/7"

    def test_cert_schema_new_value(self):
        assert CERT_SCHEMA != "killer-cert/4"
        assert CERT_SCHEMA == "killer-cert/5"


class TestFirstRunDisclosure:
    def test_envelope_mismatch_discloses_full_rerun_on_stderr(
            self, tmp_path, capsys):
        """旧键（版本变更前的 file_key）的 manifest 在场 → 信封校验失败 →
        stderr 具名 full rerun（一次性失效披露）。"""
        proj = tmp_path / "proj"
        proj.mkdir()
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        store.ensure_store_dir()
        # 旧版本落库形态：schema 同、file_key 为旧键（见旧 OPS_VERSION）
        store.manifest_path.write_text(
            '{"schema": "see1420-resume/2", "file_key": "old-key", '
            '"header_hash": "H", "scopes": {}}', encoding="utf-8")
        fresh = ResumeStoreV2(str(proj), str(target), "res://tests/")
        assert fresh.load_manifest() is None, "信封不匹配 = 无历史（全重跑）"
        err = capsys.readouterr().err
        assert "full rerun" in err, "stderr 必须具名一次性失效披露"

    def test_docs_disclose_one_time_cost_and_switch_window(self):
        """契约与 runbook 同段写明 full rerun 与「只能在两轮 Harden 之间
        切换」（§SPEC-021 docs 判据）。"""
        import re
        for rel in ("docs/contracts/mutation-execution.md",
                    "docs/runbook/mutation.md"):
            text = (REPO / rel).read_text(encoding="utf-8")
            assert re.search(r"full re-?run", text, re.I), \
                f"{rel} 必须写明 full rerun"
            assert re.search(r"between (the )?two Harden rounds|两轮 Harden",
                             text, re.I), \
                f"{rel} 必须写明只能在两轮 Harden 之间切换"
