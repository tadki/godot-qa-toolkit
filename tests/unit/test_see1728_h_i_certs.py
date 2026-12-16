"""SEE-1728 ①c —— 击杀证书函数级粒度（H）、归一化归属（I）、失败出口
（G-R12）、mutate summary 落键（G-R4 尾巴）。

行为断言：哈希是内容哈希（新增/修改**别的**函数不变化；击杀函数、其
辅助、脚本级状态变化才变化）；归一化只在证书归属路径；fail-safe 不变。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

from godot_qa_toolkit.mutation.identity import (  # noqa: E402
    CERT_SCHEMA, killer_body_sha1, killer_certificate,
    normalize_test_name)
from godot_qa_toolkit.mutation import runner as mut_runner  # noqa: E402
from godot_qa_toolkit.measurement import shadowio  # noqa: E402

SCRIPT_V1 = '''extends GutTest
const TOL := 0.01
var _probe := 1


func before_each() -> void:
\t_warm = 1


func test_kills_mutation() -> void:
\tvar v := _compute(3)
\tassert_eq(v, 3.0)


func _compute(x: int) -> float:
\treturn float(_scale(x))


func _scale(x: int) -> int:
\treturn x


func test_other_scenario() -> void:
\tassert_true(true)
'''

SCRIPT_ADD_OTHER = SCRIPT_V1.replace(
    "func test_other_scenario() -> void:",
    "func test_newcomer() -> void:\n\tassert_true(true)\n\n\n"
    "func test_other_scenario() -> void:")

SCRIPT_KILLER_CHANGED = SCRIPT_V1.replace(
    "\tvar v := _compute(3)\n\tassert_eq(v, 3.0)",
    "\tvar v := _compute(4)\n\tassert_eq(v, 4.0)")

SCRIPT_HELPER_CHANGED = SCRIPT_V1.replace(
    "func _scale(x: int) -> int:\n\treturn x",
    "func _scale(x: int) -> int:\n\treturn x + 0")

SCRIPT_STATE_CHANGED = SCRIPT_V1.replace("const TOL := 0.01",
                                         "const TOL := 0.02")


def _write(tmp_path, text):
    (tmp_path / "tests").mkdir(parents=True, exist_ok=True)
    f = tmp_path / "tests" / "test_killer.gd"
    f.write_text(text, encoding="utf-8")
    return "res://tests/test_killer.gd"


class TestHFunctionLevelHash:
    def test_other_test_added_does_not_change_hash(self, tmp_path):
        r1 = _write(tmp_path, SCRIPT_V1)
        h1 = killer_body_sha1(str(tmp_path), r1, "test_kills_mutation")
        (tmp_path / "tests" / "test_killer.gd").write_text(
            SCRIPT_ADD_OTHER, encoding="utf-8")
        h2 = killer_body_sha1(str(tmp_path), r1, "test_kills_mutation")
        assert h1 == h2, "同脚本新增别的测试函数不得使证书失效"
        assert h1 is not None

    def test_killer_body_or_helper_or_state_change_changes_hash(
            self, tmp_path):
        r1 = _write(tmp_path, SCRIPT_V1)
        h1 = killer_body_sha1(str(tmp_path), r1, "test_kills_mutation")
        variants = {
            "killer body": SCRIPT_KILLER_CHANGED,
            "called helper": SCRIPT_HELPER_CHANGED,
        }
        for label, text in variants.items():
            (tmp_path / "tests" / "test_killer.gd").write_text(
                text, encoding="utf-8")
            h = killer_body_sha1(str(tmp_path), r1, "test_kills_mutation")
            assert h != h1, f"{label} 变化必须使函数级哈希变化"
        # SEE-1756 C1 改钉：脚本级顶层状态（const/成员）退出证书指纹——
        # 证书只覆盖击杀闭包（测试体 + 传递调用的辅助/钩子 + 外部依赖）。
        (tmp_path / "tests" / "test_killer.gd").write_text(
            SCRIPT_STATE_CHANGED, encoding="utf-8")
        assert killer_body_sha1(str(tmp_path), r1,
                                "test_kills_mutation") == h1, \
            "顶层状态变化不得使击杀闭包哈希变化（C1 收窄）"

    def test_missing_function_is_uncertain(self, tmp_path):
        r1 = _write(tmp_path, SCRIPT_V1)
        assert killer_body_sha1(str(tmp_path), r1,
                                "test_not_there") is None


class TestINormalizeAndDisambiguate:
    def test_normalize_strips_parameterized_suffix(self):
        assert normalize_test_name(
            "test_purchase_rejects_non_finite_price_zero_side_effect<p0>") \
            == "test_purchase_rejects_non_finite_price_zero_side_effect"

    def test_certificate_normalizes_and_records_normalized_name(
            self, tmp_path):
        r1 = _write(tmp_path, SCRIPT_V1)
        owner = types.SimpleNamespace(
            _by_name={"test_kills_mutation": [r1]},
            owner_of=lambda n: r1 if n == "test_kills_mutation" else None)
        cert = killer_certificate(
            {"test_kills_mutation<p0>"}, owner, str(tmp_path))
        assert cert is not None, "参数化后缀必须归一化后签得出证书"
        assert cert[0]["test_name"] == "test_kills_mutation"
        assert cert[0]["schema"] == CERT_SCHEMA
        assert "killer_sha1" in cert[0] and "script_sha1" not in cert[0]

    def test_duplicate_name_resolved_by_runtime_script_header(
            self, tmp_path):
        _write(tmp_path, SCRIPT_V1)
        dup = {"test_kills_mutation": [r1 := "res://tests/test_killer.gd",
                                       "res://tests/test_killer2.gd"]}
        owner = types.SimpleNamespace(_by_name=dup,
                                      owner_of=lambda n: None)
        cert = killer_certificate(
            {"test_kills_mutation"}, owner, str(tmp_path),
            script_by_name={"test_kills_mutation": r1})
        assert cert is not None, "重名时有运行流脚本头必须按脚本归属签发"
        assert cert[0]["ownership_source"] == "runtime_script_header"
        assert cert[0]["script_path"] == r1

    def test_duplicate_without_header_unsigned_with_disclosure(
            self, tmp_path):
        dup = {"test_kills_mutation": ["res://a.gd", "res://b.gd"]}
        owner = types.SimpleNamespace(_by_name=dup,
                                      owner_of=lambda n: None)
        disclose: list = []
        cert = killer_certificate({"test_kills_mutation"}, owner,
                                  str(tmp_path), disclose=disclose)
        assert cert is None, "拿不到脚本头维持不签发"
        assert disclose and "ambiguous" in disclose[0][1]

    def test_owner_not_found_disclosed(self, tmp_path):
        owner = types.SimpleNamespace(_by_name={}, owner_of=lambda n: None)
        disclose: list = []
        cert = killer_certificate({"test_absent"}, owner, str(tmp_path),
                                  disclose=disclose)
        assert cert is None
        assert disclose == [("test_absent", "owner not found")]

    def test_old_schema_certificate_fails_validation(self, tmp_path):
        from godot_qa_toolkit.mutation.identity import certificate_valid
        _write(tmp_path, SCRIPT_V1)
        old = [{"test_name": "test_kills_mutation",
                "script_path": "res://tests/test_killer.gd",
                "script_sha1": "deadbeef", "deps_sha1": "x"}]
        assert certificate_valid(old, str(tmp_path)) is False, (
            "旧粒度证书（script_sha1 键）升级后一次性失效")


class TestGR12SelectionErrorCarriesDiagnostics:
    def test_selection_error_payload_carries_both_ledgers(
            self, tmp_path, monkeypatch, capsys):
        from godot_qa_toolkit import cli
        diag = {"source": "godot", "level": "error",
                "text": "ERROR: Parse Error on rebuild leg",
                "script": "res://tests/unit/test_bad.gd"}
        monkeypatch.setattr(cli, "_godot_bin_ready",
                            lambda root, cmd=None: ("stub", True, ""))
        monkeypatch.setattr("godot_qa_toolkit.mutation.shadow"
                            ".require_import_cache", lambda root: None)
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        shadowio.GUT_DIAGNOSTICS_LEDGER.append(dict(diag))
        mut_runner._LAST_GUT_DIAGNOSTICS.clear()
        mut_runner._LAST_GUT_DIAGNOSTICS.append(
            {"source": "godot", "level": "error",
             "text": "ERROR: Parse Error on later leg",
             "script": "res://tests/unit/test_bad.gd"})
        args = types.SimpleNamespace(project_root=str(tmp_path),
                                     reason=None)
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli._selection_error_payload(
                args, _SelectionErr("full rebuild failed"))
        out = json.loads(buf.getvalue())
        texts = json.dumps(out["summary"].get("gut_diagnostics"))
        assert "rebuild leg" in texts and "later leg" in texts, out["summary"]
        assert out["summary"]["selection_error"] is True
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        mut_runner._LAST_GUT_DIAGNOSTICS.clear()

    def test_landing_absent_when_no_diagnostics(self, tmp_path,
                                                monkeypatch, capsys):
        from godot_qa_toolkit import cli
        monkeypatch.setattr(cli, "_godot_bin_ready",
                            lambda root, cmd=None: ("stub", True, ""))
        monkeypatch.setattr("godot_qa_toolkit.mutation.shadow"
                            ".require_import_cache", lambda root: None)
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        mut_runner._LAST_GUT_DIAGNOSTICS.clear()
        args = types.SimpleNamespace(project_root=str(tmp_path))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli._selection_error_payload(
                args, _SelectionErr("selection failed"))
        out = json.loads(buf.getvalue())
        assert "gut_diagnostics" not in out["summary"]


class _SelectionErr(Exception):
    pass


class TestMutateLandingHelper:
    def test_lands_when_present_and_clears(self):
        from godot_qa_toolkit.gherkin import mutate_runner as mr
        diag = {"source": "godot", "level": "error", "text": "x"}
        mr._LAST_GUT_DIAGNOSTICS.clear()
        mr._LAST_GUT_DIAGNOSTICS.append(dict(diag))
        summary = {"feature": "demo"}
        mr._land_mutate_diagnostics(summary)
        assert summary["gut_diagnostics"] == [dict(diag)]
        assert mr._LAST_GUT_DIAGNOSTICS == []

    def test_zero_key_increment_when_empty(self):
        from godot_qa_toolkit.gherkin import mutate_runner as mr
        mr._LAST_GUT_DIAGNOSTICS.clear()
        summary = {"feature": "demo"}
        mr._land_mutate_diagnostics(summary)
        assert "gut_diagnostics" not in summary

    def test_run_mutate_calls_landing(self):
        """落键段行为断言（H-R2）：`_aggregate_verdicts` 是 run_mutate 的
        落键段——累积的诊断面必须写进它返回的 summary；删掉落点调用本
        用例即红（不再靠源码文本检索）。"""
        from godot_qa_toolkit.gherkin import mutate_runner as mr
        diag = {"source": "godot", "level": "error", "text": "Parse Error"}
        mr._LAST_GUT_DIAGNOSTICS.clear()
        mr._LAST_GUT_DIAGNOSTICS.append(dict(diag))
        out = mr._aggregate_verdicts(
            {"feature": "demo", "feature_key": "demo"}, [], [], False)
        assert out["summary"].get("gut_diagnostics") == [dict(diag)], \
            "run_mutate 的落键段必须把诊断面写进 summary（删掉落点会红）"
        assert mr._LAST_GUT_DIAGNOSTICS == [], "落键后累积面必须清空"


class TestHR1SevenGapsCovered:
    """H-R1（Atlas 探针七洞）：凡证明不了「与击杀测试无关」的内容要么进
    哈希、要么判不确定不签发；两条对照保留。"""

    BASE = ('extends GutTest\nconst T = [1,\n  2]\nenum E {A = 1}\n'
            'class Inner:\n\tfunc m():\n\t\tpass\nstatic func sh(x):\n'
            '\treturn x\nfunc _ready():\n\tpass\n@onready var r = 5\n\n'
            'func test_kills():\n\tassert_true(true)\n\n'
            'func test_brother():\n\tassert_true(sh(1) == 1)\n')

    def _hash(self, tmp_path, text, victim="test_kills"):
        (tmp_path / "t.gd").write_text(text, encoding="utf-8")
        return killer_body_sha1(str(tmp_path), "res://t.gd", victim)

    def _cases(self, base):
        # SEE-1756 C1 改钉：指纹范围 = 击杀闭包（测试体 + 传递调用的辅助
        # 函数与钩子 + 外部依赖）。顶层状态（const/enum/内部类/注解成员/
        # 未被闭包调用的函数）退出指纹——变化不再影响哈希，也不再因跨行
        # 字符串连坐拒签；闭包内的动态调用（目标是测试脚本自身）仍不签。
        return [
            ("multi-line const value", base.replace("2]", "9]"), "unchanged"),
            ("enum member value", base.replace("A = 1", "A = 7"), "unchanged"),
            ("inner-class method body",
             base.replace("\t\tpass\n", '\t\tpush_error("x")\n'),
             "unchanged"),
            ("static func helper body",
             base.replace("return x", "return x + 0"), "unchanged"),
            ("Callable dynamic call",
             base.replace("assert_true(true)",
                          'assert_true(Callable(self, "sh").call(1) == 1)'),
             "unsigned"),
            ("@onready var initializer",
             base.replace("var r = 5", "var r = 6"), "unchanged"),
            ("engine callback _ready body",
             base.replace("\tpass\n", '\tpush_error("cb")\n'),
             "unchanged"),
        ]

    def test_seven_gaps_change_hash_or_go_unsigned(self, tmp_path):
        base_hash = self._hash(tmp_path, self.BASE)
        assert base_hash is not None
        for label, text, expect in self._cases(self.BASE):
            h = self._hash(tmp_path, text)
            if expect == "changed":
                assert h != base_hash, f"{label} 后哈希必须变化"
            elif expect == "unchanged":
                assert h == base_hash, \
                    f"{label} 在闭包外（C1）——哈希不得变化"
            else:
                assert h is None, f"{label}（动态调用形态）必须不签发"

    def test_sibling_bare_name_reference_goes_unsigned(self, tmp_path):
        """H-R1：击杀体裸词引用被剔除的兄弟测试名 → 分析不了独立性，
        不签发（fail-safe 重跑）。"""
        text = ("extends GutTest\n"
                "func test_kills():\n\tassert_true(test_brother())\n\n"
                "func test_brother():\n\treturn true\n")
        (tmp_path / "t.gd").write_text(text, encoding="utf-8")
        assert killer_body_sha1(str(tmp_path), "res://t.gd",
                                "test_kills") is None, \
            "裸词引用被剔除的兄弟测试名必须不签发"

    def test_controls_brother_add_and_killer_body(self, tmp_path):
        base_hash = self._hash(tmp_path, self.BASE)
        # 对照一：新增兄弟测试 → 哈希不变（证书照旧有效）
        assert self._hash(tmp_path, self.BASE
                          + "\nfunc test_newcomer():\n\tpass\n") == \
            base_hash
        # 对照二：击杀函数体变化 → 哈希变化
        assert self._hash(
            tmp_path,
            self.BASE.replace("assert_true(true)",
                              "assert_true(true)  # c")) != base_hash


class TestDepsClosureExcludesKillerScript:
    """DEF-4（QA 第三轮，HIGH）：依赖闭包不得把**击杀脚本自身**的文件
    内容计入 `deps_sha1`——脚本自身的内容已由「整脚本减其它测试函数体」
    的 `killer_body_sha1` 覆盖；计入自身会让追加一个无关测试就整体
    失效，把工作项 H「只收紧失效范围」在端到端抵消掉（KOL 读数：
    追加无关测试后重跑 114/124，与基点无差异）。

    外部 `res://` 依赖照旧递归计入；函数体 / 本脚本内辅助函数 / 脚本级
    生命周期钩子 / 成员变量 / 常量 / preload 目标 / 外部依赖任一变化，
    证书仍须失效。断言走真实签发与校验函数（`killer_certificate` →
    `certificate_valid`），不直算哈希冒充端到端。"""

    KILLER = (
        "extends GutTest\n"
        "const TOL := 0.01\n"
        "var _probe := 1\n"
        "\n"
        "\n"
        "func before_each() -> void:\n"
        "\t_warm = 1\n"
        "\n"
        "\n"
        "func test_kills_mutation() -> void:\n"
        "\tvar v := _compute(3)\n"
        "\tassert_eq(v, 3.0)\n"
        "\n"
        "\n"
        "func _compute(x: int) -> float:\n"
        "\tvar h := preload(\"res://helpers/h.gd\")\n"
        "\treturn float(h.V * _scale(x))\n"
        "\n"
        "\n"
        "func _scale(x: int) -> int:\n"
        "\treturn x\n")
    DEP = "res://helpers/h.gd"

    def _project(self, tmp_path):
        from godot_qa_toolkit.mutation.truth_lines import \
            RuntimeOwnership
        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "helpers").mkdir(parents=True)
        (proj / "helpers" / "h.gd").write_text(
            "extends RefCounted\nconst V := 1\n", encoding="utf-8")
        script = proj / "tests" / "test_killer.gd"
        script.write_text(
            self.KILLER + f'\nconst DEP := preload("{self.DEP}")\n',
            encoding="utf-8")
        arm = {"test_to_files": {"test_killer.gd::test_kills_mutation":
                                 ["tests/test_killer.gd"]},
               "script_to_files": {}}
        doc = {"schema_version": "test-attribution/6",
               "arms": {"gut_full": arm}}
        return proj, RuntimeOwnership(str(proj), doc)

    def _cert(self, proj, ownership):
        from godot_qa_toolkit.mutation.identity import killer_certificate
        cert = killer_certificate({"test_kills_mutation"}, ownership,
                                  str(proj))
        assert cert, "证书应签发"
        return cert

    def test_certificate_survives_unrelated_test_appended(self, tmp_path):
        """追加无关测试函数后证书仍有效（DEF-4 核心判据）。"""
        from godot_qa_toolkit.mutation.identity import certificate_valid
        proj, ownership = self._project(tmp_path)
        cert = self._cert(proj, ownership)
        script = proj / "tests" / "test_killer.gd"
        script.write_text(
            script.read_text(encoding="utf-8")
            + "\n\nfunc test_newcomer() -> void:\n\tassert_true(true)\n",
            encoding="utf-8")
        assert certificate_valid(cert, str(proj)) is True, \
            "追加无关测试不得使证书失效（依赖闭包含了脚本自身）"

    def test_certificate_invalidated_by_relevant_changes(self, tmp_path):
        """SEE-1756 C1 改钉：该失效的仍然失效——闭包内函数体 / 辅助函数 /
        生命周期钩子 / 闭包引用的外部依赖。顶层状态（成员变量/常量/闭包外
        新增 preload）退出证书失效面，证书保持有效。"""
        from godot_qa_toolkit.mutation.identity import certificate_valid
        base = self.KILLER
        variants = {
            "killer body": base.replace("assert_eq(v, 3.0)",
                                        "assert_eq(v, 4.0)"),
            "called helper": base.replace("func _scale(x: int) -> int:\n"
                                          "\treturn x",
                                          "func _scale(x: int) -> int:\n"
                                          "\treturn x + 1"),
            "lifecycle hook": base.replace("func before_each() -> void:\n"
                                           "\t_warm = 1",
                                           "func before_each() -> void:\n"
                                           "\t_warm = 2"),
        }
        for label, text in variants.items():
            proj, ownership = self._project(tmp_path / label.replace(" ", "_"))
            cert = self._cert(proj, ownership)
            script = proj / "tests" / "test_killer.gd"
            script.write_text(text + f'\nconst DEP := preload("{self.DEP}")\n',
                             encoding="utf-8")
            assert certificate_valid(cert, str(proj)) is False, \
                f"{label} 变化必须使证书失效"

    def test_certificate_survives_state_outside_closure(self, tmp_path):
        """C1：闭包外的顶层状态变化不再使证书失效（成员/常量/闭包外
        新增 preload 引用）。"""
        from godot_qa_toolkit.mutation.identity import certificate_valid
        base = self.KILLER
        variants = {
            "member var": base.replace("var _probe := 1",
                                       "var _probe := 2"),
            "const": base.replace("const TOL := 0.01",
                                  "const TOL := 0.02"),
            "preload target": base
            + '\nconst DEP2 := preload("res://helpers/g2.gd")\n',
        }
        for label, text in variants.items():
            proj, ownership = self._project(tmp_path / label.replace(" ", "_"))
            cert = self._cert(proj, ownership)
            script = proj / "tests" / "test_killer.gd"
            script.write_text(text + f'\nconst DEP := preload("{self.DEP}")\n',
                             encoding="utf-8")
            assert certificate_valid(cert, str(proj)) is True, \
                f"{label}（闭包外）不得使证书失效（C1 收窄）"

    def test_certificate_invalidated_by_external_dependency_change(
            self, tmp_path):
        """外部 res:// 依赖的内容变化仍使证书失效（依赖照旧递归计入）。"""
        from godot_qa_toolkit.mutation.identity import certificate_valid
        proj, ownership = self._project(tmp_path)
        cert = self._cert(proj, ownership)
        (proj / "helpers" / "h.gd").write_text(
            "extends RefCounted\nconst V := 2\n", encoding="utf-8")
        assert certificate_valid(cert, str(proj)) is False
