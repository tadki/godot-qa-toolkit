"""SEE-1705 M7 code-b §SPEC-005④：接缝三项收口的具名钉与反例。

一、归一化前缀字符类：临时根带空格/@/+ 时整体归占位符，相邻 JSON 引号
不被吞；二、进程内 tempfile 隔离：CaseEnv 体内 tempfile 跟随隔离
TMPDIR（哪怕缓存已被体外预热），退出后进程级缓存复原；三、registries
签名：不再是空 {}，换参回放具名失败、同参回放通过。
"""

import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tests.support import replay_seam as rs
from tests.support.r6_replay_flow import CaseEnv

ROOT = "/rec/root"
HOME = "/rec/home"


# ─────────────── 收口一：归一化前缀字符类 ───────────────

@pytest.mark.parametrize("prefix", [
    "/tmp/my root@2+",
    "/tmp/see+1705 @host",
])
def test_normalize_special_char_temp_root_becomes_placeholder(prefix):
    text = f"{prefix}/gqt-shadow-ab12cd34-7-xy09zz/gut.log"
    assert normalize_of(text) == "{SHADOW}/gut.log"
    text2 = f"{prefix}/gqt-user-ab12cd34xyz/sink.txt"
    assert normalize_of(text2) == "{GQT-TMP}/sink.txt"


def test_normalize_log_line_prefix_text_is_preserved():
    """返修钉（§SPEC-005④）：日志行形态——`[INFO]:`/`using [` 等路径
    之前的同行文字原样保留（`[` 是文字与路径的分界；空格/@/+ 在临时根
    段内仍整体归占位符）。ANSI 转义与换行后行首路径两种形态都钉。"""
    text = (f"Godot Engine v4.6.2\n\n---  GUT  ---\n"
            f"\x1b[1m[INFO]:  \x1b[0musing [{HOME}/tmp/w x@2+/"
            f"gqt-user-u1/sink.txt] for temporary output")
    out = rs.normalize_text(text, ROOT, HOME)
    assert "using [" in out and "] for temporary output" in out
    assert "[INFO]:  " in out
    assert "{GQT-TMP}/sink.txt]" in out
    # 换行后行首路径（无 `[` 包裹）也整体吞
    text2 = f"---  GUT  ---\n{HOME}/tmp/w x@2+/gqt-shadow-ab12cd34-7-carol/x"
    out2 = rs.normalize_text(text2, ROOT, HOME)
    assert out2 == "---  GUT  ---\n{SHADOW}/x"


def test_normalize_adjacent_json_quotes_not_swallowed():
    text = f'{{"cwd": "{HOME}/tmp/gqt-user-u1/sink.txt", "n": 1}}'
    out = rs.normalize_text(text, ROOT, HOME)
    assert out.startswith('{"cwd": ')
    assert out.endswith('", "n": 1}')
    assert "{GQT-TMP}" in out
    assert '"' not in "{GQT-TMP}"


def test_normalize_two_occurrences_and_quote_boundaries():
    text = (f'{{"a": "{HOME}/tmp/w x@gqt-shadow-ab12cd34-1-bob/t",'
            f' "b": "{HOME}/tmp/gqt-user-zz9/incr"}}')
    out = rs.normalize_text(text, ROOT, HOME)
    # 引号是吞并边界：{HOME} 占位符留在引号后、路径其余部分连同空格/@
    # 一起归占位符（贪心吞到最后一个斜杠，逐 run 确定性）
    assert out == ('{"a": "{HOME}/tmp/w x@{SHADOW}/t",'
                   ' "b": "{GQT-TMP}/incr"}')


def normalize_of(text):
    return rs.normalize_text(text, ROOT, HOME)


# ─────────────── 收口二：进程内 tempfile 隔离 ───────────────

def test_caseenv_tempfile_follows_isolated_tmpdir_even_after_prime(tmp_path):
    tempfile.mkdtemp()  # 体外预热：进程级缓存已按进入前 TMPDIR 定型
    before = tempfile.tempdir
    home = tmp_path / "home"
    with CaseEnv(home, None):
        assert tempfile.tempdir == str(home / "tmp")
        d = tempfile.mkdtemp()
        assert str(home / "tmp") in d, (d, home / "tmp")
    assert tempfile.tempdir == before
    after = tempfile.mkdtemp()
    assert str(home / "tmp") not in after


def test_caseenv_tempfile_restored_when_body_raises(tmp_path):
    before = tempfile.tempdir
    home = tmp_path / "home2"
    with pytest.raises(RuntimeError, match="boom"):
        with CaseEnv(home, None):
            raise RuntimeError("boom")
    assert tempfile.tempdir == before


# ─────────────── 收口三：registries 签名 ───────────────

def _registries_entry(consume=True):
    from tests.support.replay_seam import _sig_registries

    return _sig_registries((ROOT, "run-uuid-1", ["/xdg-a"], consume),
                           {}, ROOT, HOME)


def test_registries_signature_is_real_not_empty():
    sig = _registries_entry()
    assert sig != {}
    assert sig["root"] == "{ROOT}"
    assert sig["run_uuid"] == "run-uuid-1"
    assert sig["consume"] is True


def test_registries_changed_args_replay_named_failure(tmp_path):
    import godot_qa_toolkit.measurement.shadowio as shadowio

    manifest = {"entries": [{"site": "registries",
                             "sig": _registries_entry(), "payload": []}]}
    home = tmp_path / "home"
    home.mkdir()
    with pytest.raises(rs.ReplayMismatch, match="signature mismatch"):
        with rs.replay_seams(manifest, str(tmp_path), str(home)):
            # 换参：consume 口径不同 → 签名不符 → 具名失败（真站点经
            # 包装器调用，光标不前进）
            shadowio._read_registries(Path(tmp_path), "run-uuid-1",
                                      [home], False)


def test_registries_same_args_replay_consumes_entry(tmp_path):
    import godot_qa_toolkit.measurement.shadowio as shadowio

    manifest = {"entries": [{"site": "registries",
                             "sig": _registries_entry(), "payload": []}]}
    home = tmp_path / "home2"
    home.mkdir()
    with rs.replay_seams(manifest, str(tmp_path), str(home)):
        # 回放返回录制载荷（空 payload → 空元组），不触真引擎；条目被
        # 消费（退出无残留）即签名与序都对上
        result = shadowio._read_registries(Path(tmp_path), "run-uuid-1",
                                           [home], True)
    assert result == ()


def test_normalize_direct_host_gut_timing_marker_value():
    """SEE-1733 ①g 返修二（case_e 漂移根因）：K-1 让直驱宿主上报本组
    实际耗时，marker `GQT_GUTTIMING gut_ms=<数值>` 每次运行都不同——
    归一化必须把数值换占位符（标记行本身保留，同 GUT 耗时行 `Time {T}s`
    一类），否则冷直驱输出文本进不了跨 run 比对。"""
    text = ("GQT_DIRECT_SCRIPTS=2/2 bail=false\n"
            "GQT_GUTTIMING gut_ms=420\n")
    out = rs.normalize_text(text, ROOT, HOME)
    assert "GQT_GUTTIMING gut_ms={GUT-MS}" in out, out
    assert "420" not in out
    # 两次运行的同一 marker 归一后逐字相等
    other = rs.normalize_text(
        "GQT_DIRECT_SCRIPTS=2/2 bail=false\n"
        "GQT_GUTTIMING gut_ms=1735\n", ROOT, HOME)
    assert out == other
