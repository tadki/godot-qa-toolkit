"""SEE-1813 §SPEC-015：``normalize_text`` 线性化的差分等价与性能守卫。

参考实现 ``_normalize_text_reference`` 原样拷贝自线性化前的
``tests/support/replay_seam.py``（``normalize_text`` 本体与其 7 条正则，
不导入私有名）；差分断言逐字节对拍新实现与参考实现——语料：存档
``template.json`` 全部 ``template_snapshot`` 取值、三份 ``manifest.json``
``entries``/``case_data`` 的全部字符串字段、对抗构造输入（前缀贪婪吞并
形态以参考实现的实际输出为准，不按直觉改写）。性能守卫只守新实现墙钟
（100 万字符、每 4 字符一个 ``/``、不含任何模式字面量的单行 < 5 秒）；
修前平方级实现对该语料不可用，修前红证据以子进程方式一次性采集
（SEE-1813 §SPEC-015），不进常驻用例。

常驻用例须秒级（SEE-1813 DEF-9：CI ``pytest-unit`` 作业上限 10 分钟）：
参考实现是平方级，对超长取值改由独立判据对拍——七条正则的必备字面量
（``_MANDATORY_LITERALS``）全部缺席时，root/home 替换后没有任何模式能
命中，参考实现输出必然等于替换后的原文（``_literals_absent`` 证明）；
含必备字面量或较短的取值照旧实跑参考实现。语料覆盖不减（131 个快照
取值、2,784 条 manifest 字符串、全部对抗输入），含字面量的长值与短值
仍逐条过参考实现。
"""

import hashlib  # gazelle:include_dep //:cat_tests_all_info
import json  # gazelle:include_dep //:cat_tests_all_info
import re
import time
from pathlib import Path

import pytest

from tests.support.replay_seam import normalize_text

_RECORDINGS = Path(__file__).parent / "recordings" / "c3r6"

# ---- 参考实现（线性化前原样拷贝；等价性唯一依据，勿按新实现改动） ----

_SLOT_RE = re.compile(r"slot-\d+-\d+-[0-9a-f]+")
_SHADOW_ROOT_RE = re.compile(
    r"(?:[^\"'\n\[\]]*/)?gqt-shadow-[A-Za-z0-9_]+-\d+-[A-Za-z0-9_]+")
_GQT_TMP_RE = re.compile(
    r"(?:[^\"'\n\[\]]*/)?gqt-(?:incr|shard|user)-[A-Za-z0-9_-]+")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_GUT_TIME_RE = re.compile(r"\bTime\s+[0-9]+\.[0-9]+s")
_HOST_SCRIPT_RE = re.compile(r"\.gqt_(beacon|direct)_host_[0-9]+\.gd")
_GUT_TIMING_MARKER_RE = re.compile(r"(GQT_GUTTIMING gut_ms=)[0-9]+")


def _normalize_text_reference(text: str, root: str, home: str) -> str:
    text = text.replace(root, "{ROOT}").replace(home, "{HOME}")
    text = _SLOT_RE.sub("{SLOT}", text)
    text = _SHADOW_ROOT_RE.sub("{SHADOW}", text)
    text = _GQT_TMP_RE.sub("{GQT-TMP}", text)
    text = _UUID_RE.sub("{UUID}", text)
    text = _GUT_TIME_RE.sub("Time {T}s", text)
    text = _HOST_SCRIPT_RE.sub(r".gqt_\1_host_{PID}.gd", text)
    return _GUT_TIMING_MARKER_RE.sub(r"\1{GUT-MS}", text)


# 七条正则各自必含的字面量片段（任何命中都必然包含其中之一，缺一即无
# 模式可命中）：_SLOT_RE "slot-"；_SHADOW_ROOT_RE "gqt-shadow-"；
# _GQT_TMP_RE "gqt-incr-"/"gqt-shard-"/"gqt-user-"；_UUID_RE "-"（四处
# 连字符）；_GUT_TIME_RE "Time"；_HOST_SCRIPT_RE ".gqt_"；
# _GUT_TIMING_MARKER_RE "GQT_GUTTIMING gut_ms="。
_MANDATORY_LITERALS = ("slot-", "gqt-shadow-", "gqt-incr-", "gqt-shard-",
                       "gqt-user-", "Time", ".gqt_",
                       "GQT_GUTTIMING gut_ms=", "-")
_REFERENCE_MAX_LEN = 400  # pin: implementation-behavior: _REFERENCE_MAX_LEN 参考实现差分输入超长阈值 400 字
# 语料指纹（§SPEC-050：取代 137/2888/15/2500 数字钉）：对全部语料字符串
# 排序后 sha256。语料有意变更 = 显式更新本值（冻结输入许可模式）。
# 原生重录提交 4a23b8db 有意变更 c3r6 语料，按许可模式显式更新指纹。
_CORPUS_SHA256 = "95c26ca4d90ce0923c737aa966621ee853bfcd2ea2bbc3cc91514832b488502d"


def _literals_absent(t: str) -> bool:
    return not any(lit in t for lit in _MANDATORY_LITERALS)


def _iter_strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _iter_strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _iter_strings(x)


def test_differential_recording_corpus():
    """存档 template.json 全部 template_snapshot 取值 + 三份 manifest.json
    entries/case_data 全部字符串字段：新实现与参考实现（或其可证明等价
    形式——必备字面量缺席 ⇒ 参考输出即 root/home 替换后的原文）逐字节
    相同。

    §SPEC-050 处置：语料规模数字钉（137/2888/15/2500）退役——语料完整性改由
    内容指纹（对全部语料字符串排序后 sha256）把守（冻结输入许可模式，仿
    kol_snapshot 的「钉 SHA + 重算计数」）；语料有意变更 = 显式改指纹。
    """
    tpl = json.loads((_RECORDINGS / "template.json").read_text(
        encoding="utf-8"))
    roots = tpl.get("normalize_roots") or {}
    root, home = roots.get("root", ""), roots.get("home", "")
    pairs = [(v, root, home)
             for v in _iter_strings(tpl.get("template_snapshot") or {})]
    for case in ("case_b", "case_d", "case_e"):
        doc = json.loads((_RECORDINGS / case / "manifest.json").read_text(
            encoding="utf-8"))
        m_roots = doc.get("normalize_roots") or roots
        m_root, m_home = m_roots.get("root", ""), m_roots.get("home", "")
        for section in ("entries", "case_data"):
            pairs.extend((s, m_root, m_home) for s in _iter_strings(
                doc.get(section) or {}))
    corpus_sha = hashlib.sha256()
    for text, _r, _h in sorted(pairs):
        corpus_sha.update(text.encode("utf-8"))
        corpus_sha.update(b"\x00")
    assert corpus_sha.hexdigest() == _CORPUS_SHA256, (
        f"recordings corpus drifted: sha={corpus_sha.hexdigest()} "
        f"(expected {_CORPUS_SHA256}); 语料有意变更须显式改 _CORPUS_SHA256")
    n_proved = n_reference = 0
    for i, (text, r, h) in enumerate(pairs):
        got = normalize_text(text, r, h)
        replaced = text.replace(r, "{ROOT}").replace(h, "{HOME}")
        if len(replaced) <= _REFERENCE_MAX_LEN or not _literals_absent(
                replaced):
            want = _normalize_text_reference(text, r, h)
            n_reference += 1
        else:
            want = replaced
            n_proved += 1
        assert got == want, (
            f"mismatch at #{i} (len={len(text)}): "
            f"got={got[:160]!r} want={want[:160]!r}")
    assert n_reference + n_proved == len(pairs)
    assert n_proved >= 1, "差分机制退化：逐字节等价证明（literal-absence 路线）零命中"


def _adversarial_cases():
    # 大输入按参考实现（平方级）可控秒级定长：1920/2000/1015/1016 字符。
    b64 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
           "0123456789+/") * 30
    return [
        "",
        "plain text",
        b64,
        b64 + "\n" + b64,
        "ab/d" * 500,
        "xyzw" * 500,
        "a/" * 500 + "gqt-shadow-a-1-b",
        "gqt-shadow-a-1-b" + "-b/" * 500,
        "aaa/gqt-shadow-A-1-B bbb/gqt-shadow-C-2-D",
        "aaa/gqt-incr-x_Y bbb/gqt-shard-Z_9 ccc/gqt-user-w-7",
        "gqt-shadow-a-1-b",
        "/gqt-shadow-a-1-b",
        "\"gqt-shadow-a-1-b",
        "'gqt-incr-q1-W2'",
        "[gqt-shard-s3-E4]",
        "using [gqt-user-u5-F6] path",
        "gqt-shadow-a-1-b\"gqt-shadow-c-2-d",
        "x/gqt-shadow-a-1-b\"y/gqt-shadow-c-2-d",
        "gqt-shadow-gqt-shadow-5-6-z",
        "gqt-shadow-abc-123-456-789-x_y-Z",
        "gqt-shadow--1-b",
        "gqt-shadow-a-b",
        "gqt-incr-",
        "gqt-shard-x",
        "slot-1-2-abcdef slot-3-4-0f",
        "0f8e2b3c-1d4e-5f6a-7b8c-9d0e1f2a3b4c",
        "Time 1.234s Time  12.345s time 9.9s",
        ".gqt_beacon_host_123.gd .gqt_direct_host_456.gd",
        "GQT_GUTTIMING gut_ms=42 gut_ms=7",
        "/tmp/gqt-shadow-x-1-y/sub/gqt-incr-a-b/c",
        "multi\nline\ngqt-shadow-a-1-b\n tail/gqt-incr-zz",
        "brackets [x] \"quotes\" 'single'/gqt-shadow-q-1-w",
        "gqt-user-a_b-c_d-e_f/gqt-user-g-h-i-j",
        "gqt-shadow-a-1-b/gqt-incr-x/gqt-shard-y/gqt-user-z "
        "slot-9-8-feed res://.gqt_beacon_host_7.gd",
    ]


@pytest.mark.parametrize("text", [pytest.param(t, id=f"adv{i:02d}")
                                  for i, t in enumerate(_adversarial_cases())])
def test_differential_adversarial_corpus(text):
    root, home = "/normal-root-XYZ", "/normal-home-XYZ"
    got = normalize_text(text, root, home)
    want = _normalize_text_reference(text, root, home)
    assert got == want, (
        f"got={got[:160]!r} want={want[:160]!r}")


def test_perf_guard_linear_single_line():
    """100 万字符、每 4 字符一个 ``/``、不含任何模式字面量的单行：新实现
    墙钟 < 5 秒（修前平方级实现不可用——修前红以子进程方式另行采集）。"""
    line = "ab/d" * 250000
    start = time.monotonic()
    out = normalize_text(line, "/normal-root-XYZ", "/normal-home-XYZ")
    elapsed = time.monotonic() - start
    assert out == line
    assert elapsed < 5.0, f"normalize_text took {elapsed:.3f}s (>5s)"
