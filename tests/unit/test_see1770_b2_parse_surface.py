"""SEE-1770 §SPEC-003 B2：gherkin 解析残留收敛到 gutexec.parse 导出面。

特征钉（收口前后都绿）：已登记漂移的现状语义逐位钉住——
- ANSI 剥除两档：``gutexec.parse.strip_ansi`` 只剥 SGR（``\\x1b[...m``）；
  ``gherkin.run._strip_ansi`` 剥全 CSI（终字节任意字母），suite 与
  mutate_runner 复用 run 的实现；
- 测试流证据两档：``run._EXECUTED_TEST_RE`` 大小写不敏感（(?mi)），
  ``mutate_runner._TEST_STREAM_RE`` 大小写敏感（(?m)——已登记漂移）；
- 证据守卫 ``parse.has_run_evidence`` 认测试流行与逐测试标记。

单源接线钉（随收口落地）：模式文本只定义在 ``gutexec.parse``，各消费方
按既有档位导入同一编译对象；B2 复核裁决（2026-12-20）本批保留双档、
不做语义归一，本批不改任何判定。
"""

from godot_qa_toolkit.gherkin import mutate_runner, run, suite
from godot_qa_toolkit.gutexec import parse

SGR = "\x1b[31m"
NON_SGR_CSI = "\x1b[2J"
RESET = "\x1b[0m"


def test_parse_strip_ansi_is_sgr_only():
    """特征钉：parse 档只剥 SGR——非 SGR CSI（清屏/光标）保留在流里。"""
    assert parse.strip_ansi(f"{SGR}* test_x{RESET}") == "* test_x"
    assert NON_SGR_CSI in parse.strip_ansi(f"{NON_SGR_CSI}* test_x")


def test_run_strip_ansi_is_full_csi():
    """特征钉：run 档剥全 CSI（F3' 修法档）。"""
    assert run._strip_ansi(f"{SGR}* test_x{RESET}") == "* test_x"
    assert run._strip_ansi(f"{NON_SGR_CSI}* test_x") == "* test_x"


def test_ansi_tier_drift_pinned():
    """特征钉：两档对非 SGR CSI 的判定差异就是已登记漂移本体。"""
    sample = f"{NON_SGR_CSI}* test_x"
    assert parse.strip_ansi(sample) != run._strip_ansi(sample)


def test_suite_and_mutate_runner_reuse_run_strip():
    """特征钉：suite 与 mutate_runner 复用 run 的剥除实现（同一对象）。"""
    assert suite._strip_ansi is run._strip_ansi
    assert mutate_runner._strip_ansi is run._strip_ansi


def test_run_executed_test_re_case_insensitive():
    assert run._EXECUTED_TEST_RE.search("* TEST_Upper_A") is not None
    assert run._EXECUTED_TEST_RE.search("- test_lower") is not None


def test_mutate_test_stream_re_case_sensitive():
    """特征钉：mutate 档 (?m) 缺 i——大写 test_ 名不计（已登记漂移）。"""
    assert mutate_runner._TEST_STREAM_RE.search("* test_lower") is not None
    assert mutate_runner._TEST_STREAM_RE.search("* TEST_Upper_A") is None


def test_parse_evidence_sees_status_tags_and_ci_lines():
    assert parse.has_run_evidence(f"{SGR}[Passed]{RESET}")
    assert parse.has_run_evidence(f"{SGR}* test_fast")
    assert parse.has_run_evidence("- TEST_UPPER_X")
    assert not parse.has_run_evidence("no evidence here")


def test_patterns_single_sourced_in_gutexec_parse():
    """单源接线钉：消费方持有的是 gutexec.parse 导出的同一编译对象。"""
    assert run._EXECUTED_TEST_RE is parse.TEST_STREAM_LINE_RE_MI
    assert mutate_runner._TEST_STREAM_RE is parse.TEST_STREAM_LINE_RE_M
    assert run._ANSI_ESCAPE_RE is parse.ANSI_CSI_RE
