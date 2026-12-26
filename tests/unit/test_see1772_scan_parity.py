"""SEE-1772 §SPEC-002 静态扫描原语族：新旧实现对照测试。

"旧"侧 = 基线 ``7a497aca`` 各消费方实现的逐字冻结快照（仅本文件内对照用，
不进生产路径）；"新"侧 = 共享原语模块 ``mutation/gdscan.py``。

全量对照之外，已裁决漂移（issue description §SPEC-002 点名项与本批实施
中新证实的边缘漂移）在 ``test_documented_drift_*`` 显式断言：新实现取哪
一形、旧哪一实现被改变、判定方向如何，逐条落字。未列漂移的原语必须
全量一致。
"""


from __future__ import annotations

import re
from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import channel_router
from godot_qa_toolkit import gdscan


# ───────────────────────── 旧实现冻结快照（基线 7a497aca） ──────────────

# gdself.py:32 —— 不锚右括号（插值动态 load 捕获，gdself 专有语义）
_OLD_GDSELF_RES_LIT_RE = re.compile(r'\b(?:preload|load)\s*\(\s*"([^"]+)"')
# channel_router.py:29 / testscan.py:22 —— 锚右括号（静态可扫边语义）
_OLD_RES_CALL_RE = re.compile(r'\b(?:preload|load)\s*\(\s*"([^"]+)"\s*\)')
# gdstatic.py:39 / gdself.py:34 —— 容忍缩进的 class_name
_OLD_CLASS_NAME_RE = re.compile(r"^\s*class_name\s+([A-Za-z_]\w*)", re.M)
# channel_router.py:42 —— 仅顶层（零缩进）class_name
_OLD_CHANNEL_CLASS_NAME_RE = re.compile(
    r"^class_name\s+([A-Za-z_]\w*)", re.MULTILINE)
# gdself.py:119 —— 不容忍等号空格、锚行尾
_OLD_GDSELF_AUTOLOAD_RE = re.compile(
    r'^(\w+)="\*?res://(.+?)"\s*$', re.MULTILINE)
# beacon.py:158 —— 容忍等号空格
_OLD_BEACON_AUTOLOAD_RE = re.compile(r'^(\w+)\s*=\s*"(\*?)(res://[^"]+)"')
# channel_router.py:34-40 —— 正则剥除（channel_router 语义）
_OLD_CODE_NOISE = re.compile(
    r'#.*?$'
    r'|"""(?:\\.|[^\\])*?"""'
    r"|'''(?:\\.|[^\\])*?'''"
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'",
    re.MULTILINE)


def _old_gdself_strip_noise(text: str) -> str:
    """gdself.py:42-73 状态机剥除，逐字快照。"""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "#":
            while i < n and text[i] != "\n":
                i += 1
            out.append(" ")
        elif c in "\"'":
            triple = text[i:i + 3] == c * 3
            quote = c * 3 if triple else c
            i += len(quote)
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text.startswith(quote, i):
                    i += len(quote)
                    break
                i += 1
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _old_gdself_parse_autoloads(pg_text: str) -> dict:
    """gdself.py:122-138 逐字快照（段截取 + 不容忍正则）。"""
    lines: list[str] = []
    in_section = False
    for line in pg_text.splitlines():
        if line.strip().startswith("["):
            in_section = line.strip() == "[autoload]"
            continue
        if in_section and "=" in line:
            lines.append(line)
    return {m.group(1): "res://" + m.group(2).casefold()
            for m in _OLD_GDSELF_AUTOLOAD_RE.finditer("\n".join(lines))}


def _old_beacon_autoload_entries(text: str) -> dict:
    """beacon.py:161-180 autoload_map 循环体逐字快照（容忍形，{res→名}）。"""
    in_section = False
    out: dict = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_section = line == "[autoload]"
            continue
        if not in_section or "=" not in line:
            continue
        m = _OLD_BEACON_AUTOLOAD_RE.match(line)
        if m:
            out[m.group(3)] = m.group(1)
    return out


def _old_gdself_iter_sources(root: Path):
    """gdself.py:141-151 逐字快照（根级前缀排除缓存目录）。"""
    for path in sorted(root.rglob("*")):
        if not path.is_file() or ".git" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith(".qa-cache/") or rel.startswith(".godot/"):
            continue
        suffix = path.suffix.casefold()
        if suffix == ".gd" or suffix in (".tscn", ".tres"):
            yield path, rel


def _old_channel_iter_sources(project_root: str) -> list:
    """channel_router.py:75-83 逐字快照（模式枚举 + parts 排除）。"""
    root = Path(project_root)
    excluded = {".git", ".qa-cache", ".godot"}
    out: list = []
    for pattern in ("*.gd", "*.tscn", "*.tres"):
        for p in root.rglob(f"**/{pattern}"):
            if not (excluded & set(p.parts)):
                out.append(p)
    return sorted(set(out))


# ─────────────────────────────── 语料 ───────────────────────────────

AUTOLOAD_TEXTS = {
    "standard": (
        "[application]\n"
        'config/name="demo"\n'
        "\n"
        "[autoload]\n"
        'EventBus="*res://autoload/event_bus.gd"\n'
        'TimeService="res://autoload/time_service.gd"\n'
        "\n"
        "[rendering]\n"
        'renderer="forward_plus"\n'),
    "space_form": '[autoload]\nEventBus = "*res://autoload/event_bus.gd"\n',
    "trailing_comment": (
        '[autoload]\nEventBus="res://autoload/event_bus.gd" # main bus\n'),
    "res_line_outside_section": (
        "[application]\n"
        'run/main_scene="res://scenes/main.tscn"\n'
        "\n"
        "[autoload]\n"
        'EventBus="*res://autoload/event_bus.gd"\n'),
    "unterminated_quote": '[autoload]\nEventBus="res://autoload/event_bus.gd\n',
    "empty_section": "[autoload]\n",
}

GD_TEXTS = [
    "class_name Foo\nextends Node\n",
    "extends Node\n",
    "class Inner:\n\tvar x = 1\n\nclass_name Top\n",
    "    class_name Indented\n",
    'var s = "class_name Fake"\n# class_name Commented\n',
    'var d = """\nclass_name InString\n"""\nclass_name Real\n',
]

RES_TEXTS = [
    'var a = preload("res://a.gd")\n',
    'var b = load("res://dir/b.gd")\n',
    'var c = load("res://x/%s.gd" % id)\n',
    'var d = preload("uid://abc123")\n',
    'var e = load("user://save.bin")\n',
    'var f = preload ("res://spaced.gd")\n',
    'var g = preload42("res://not_a_call.gd")\n',
    "var h = preload(\n\t\"res://multiline.gd\"\n)\n",
    'var i = load("res://tail.gd") and preload("res://two.gd")\n',
]

NOISE_TEXTS = [
    "var x = 1 # trailing\n# full line\nvar y = 2\n",
    'var s = "a # b" # real comment\n',
    'var t = "quote \\" inside"\n',
    'var d = """\nmulti\nline # not comment\n"""\nclass_name Foo\n',
    "var c = '''triple single'''\n",
    "var u = 'single'\n",
    'var broken = "unclosed\nvar after = 1\n',
    "",
]


# ─────────────────────────────── 对照 ───────────────────────────────

@pytest.mark.parametrize("text", GD_TEXTS, ids=lambda t: t[:20])
def test_class_name_regex_parity(text):
    """新 class_name 正则与旧容忍形（gdstatic/gdself）全量一致。"""
    assert gdscan.CLASS_NAME_DECL_RE.findall(text) \
        == _OLD_CLASS_NAME_RE.findall(text)


def test_class_name_regex_delta_vs_channel_strict_form():
    """裁决漂移③：channel_router 旧形仅认零缩进；单源取容忍形（gdstatic/
    gdself 口径）。channel_router 方向保守：缩进 class_name 多识别一条
    compile-time 边 → 只会多判冷（丢速度不丢正确性）。"""
    indented = "    class_name Indented\n"
    assert gdscan.CLASS_NAME_DECL_RE.findall(indented) == ["Indented"]
    assert _OLD_CHANNEL_CLASS_NAME_RE.findall(indented) == []


@pytest.mark.parametrize("text", RES_TEXTS, ids=lambda t: t.strip()[:24])
def test_res_literal_regex_parity_unanchored(text):
    """RES_LITERAL_RE 与 gdself 旧形（不锚右括号）全量一致。"""
    assert gdscan.RES_LITERAL_RE.findall(text) \
        == _OLD_GDSELF_RES_LIT_RE.findall(text)


@pytest.mark.parametrize("text", RES_TEXTS, ids=lambda t: t.strip()[:24])
def test_res_call_regex_parity_anchored(text):
    """RES_CALL_RE 与 channel_router/testscan 旧形（锚右括号）全量一致。"""
    assert gdscan.RES_CALL_RE.findall(text) == _OLD_RES_CALL_RE.findall(text)


def test_res_regex_variants_stay_two_forms():
    """两种形态是有意的域语义（gdself 靠不锚形捕获插值前缀做动态兜底；
    channel_router/testscan 靠锚形只采静态可扫边）——单源 = 两形都只在
    共享模块定义，不合并为一。"""
    interp = 'var c = load("res://x/%s.gd" % id)\n'
    assert gdscan.RES_LITERAL_RE.findall(interp) == ["res://x/%s.gd"]
    assert gdscan.RES_CALL_RE.findall(interp) == []


@pytest.mark.parametrize("text", NOISE_TEXTS, ids=str)
def test_strip_noise_state_machine_parity(text):
    """strip_noise 与 gdself 旧状态机逐字节一致。"""
    assert gdscan.strip_noise(text) == _old_gdself_strip_noise(text)


def test_code_noise_regex_parity():
    """CODE_NOISE_RE 与 channel_router 旧正则剥除逐字节一致。"""
    for text in NOISE_TEXTS:
        assert gdscan.CODE_NOISE_RE.sub(" ", text) \
            == _OLD_CODE_NOISE.sub(" ", text)


def test_code_noise_regex_keeps_channel_semantics():
    """裁决漂移④（保留理由）：正则剥除对未闭合单行串不吞行外内容，
    状态机吞到 EOF——两者是有意的边缘语义差，均单源保留，不互改。"""
    broken = 'var broken = "unclosed\nvar after = 1\n'
    stripped = gdscan.strip_noise(broken)
    assert "var after" not in stripped
    assert "var after" in gdscan.CODE_NOISE_RE.sub(" ", broken)


@pytest.mark.parametrize("name", sorted(AUTOLOAD_TEXTS))
def test_autoload_parse_parity_with_beacon(name):
    """新 parse_autoloads（{名→res://路径}）与 beacon 旧容忍形（{res→名}
    反转投影）全量一致（含段外行不采）。"""
    text = AUTOLOAD_TEXTS[name]
    new = gdscan.parse_autoloads(text)
    old_inverted = {v: k for k, v in _old_beacon_autoload_entries(text).items()}
    assert new == old_inverted


def test_autoload_parse_projections():
    """标准形两个投影逐值一致：{名→res://路径} 与 {res://路径→名}。"""
    parsed = gdscan.parse_autoloads(AUTOLOAD_TEXTS["standard"])
    assert parsed == {
        "EventBus": "res://autoload/event_bus.gd",
        "TimeService": "res://autoload/time_service.gd",
    }
    inverted = {v: k for k, v in parsed.items()}
    assert inverted == _old_beacon_autoload_entries(
        AUTOLOAD_TEXTS["standard"])


@pytest.mark.parametrize("name", ["space_form", "trailing_comment"])
def test_documented_drift_autoload_space_and_comment_tolerance(name):
    """裁决漂移①：等号空格与行尾注释。gdself 旧形漏识（零引用守卫漏报
    方向），beacon 旧形容忍；单源取容忍形 = beacon 口径。判定方向：
    gdself 只会多识 autoload，零引用守卫不再漏报。"""
    text = AUTOLOAD_TEXTS[name]
    new = gdscan.parse_autoloads(text)
    assert new  # 新实现识得
    assert _old_beacon_autoload_entries(text)  # beacon 旧形识得
    assert _old_gdself_parse_autoloads(text) == {}  # gdself 旧形漏识


@pytest.mark.parametrize("name", sorted(AUTOLOAD_TEXTS))
def test_autoload_parse_delta_vs_gdself_only_on_adjudicated(name):
    """gdself 侧漂移只发生在已裁决两例；其余语料全量一致（含段外行）。"""
    text = AUTOLOAD_TEXTS[name]
    new = gdscan.parse_autoloads(text)
    old = _old_gdself_parse_autoloads(text)
    if name in ("space_form", "trailing_comment"):
        assert new and not old
        return
    new_folded = {k: v.casefold() for k, v in new.items()}
    assert new_folded == old


def test_exclusion_set_canonical_value():
    """排除集单源值 = 三个消费方既有集合的同一并集（零成员增减）。"""
    assert gdscan.EXCLUDED_SCAN_DIRS == {".git", ".qa-cache", ".godot"}


def _tree(tmp_path: Path, layout: dict) -> Path:
    for rel, content in layout.items():
        p = tmp_path / rel
        if content is None:
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
    return tmp_path


def test_iter_project_sources_parity_with_channel_router(tmp_path):
    """新枚举与 channel_router 旧形在常规树上全量一致（排序、集合）。"""
    root = _tree(tmp_path, {
        "main.gd": "extends Node\n",
        "scenes/a.tscn": "[gd_scene]\n",
        "data/x.tres": "[gd_resource]\n",
        "tests/unit/t.gd": "extends Node\n",
        "addons/gut/gut.gd": "extends Node\n",
    })
    new_rels = [rel for _p, rel in gdscan.iter_project_sources(root)]
    new_paths = [p for p, _rel in gdscan.iter_project_sources(root)]
    assert new_rels == ["addons/gut/gut.gd", "data/x.tres", "main.gd",
                        "scenes/a.tscn", "tests/unit/t.gd"]
    assert new_paths == _old_channel_iter_sources(str(root))


def test_documented_drift_enumeration_nested_cache_dirs(tmp_path):
    """裁决漂移②a：gdself 旧形只排根级 .qa-cache/.godot 前缀，嵌套副本
    会被当项目源扫进索引；单源取 parts 口径（与 channel_router/gdstatic
    一致）。方向：缓存产物不再进源集合。"""
    root = _tree(tmp_path, {
        "main.gd": "extends Node\n",
        "sub/.qa-cache/cached.gd": "extends Node\n",
        ".qa-cache/root_cached.gd": "extends Node\n",
        ".godot/editor.gd": "extends Node\n",
    })
    new_rels = [rel for _p, rel in gdscan.iter_project_sources(root)]
    assert new_rels == ["main.gd"]
    old_gdself_rels = [rel for _p, rel in _old_gdself_iter_sources(root)]
    assert "sub/.qa-cache/cached.gd" in old_gdself_rels
    old_channel = [p.relative_to(root).as_posix()
                   for p in _old_channel_iter_sources(str(root))]
    assert old_channel == ["main.gd"]


def test_documented_drift_enumeration_casefold_suffix(tmp_path):
    """裁决漂移②b：channel_router 旧形按大小写敏感 glob 枚举，`.GD` 等
    大写后缀不进源集合（gdself 旧形 casefold 后缀，进）；单源取 casefold
    口径。方向：channel_router 保守——大写后缀文件多进闭包面。"""
    root = _tree(tmp_path, {
        "Upper.GD": "extends Node\n",
        "Scene.TSCN": "[gd_scene]\n",
    })
    new_rels = [rel for _p, rel in gdscan.iter_project_sources(root)]
    assert new_rels == ["Scene.TSCN", "Upper.GD"]
    old_gdself_rels = [rel for _p, rel in _old_gdself_iter_sources(root)]
    assert old_gdself_rels == new_rels
    assert _old_channel_iter_sources(str(root)) == []


def test_documented_drift_enumeration_broken_symlink(tmp_path):
    """裁决漂移②c：channel_router 旧形不查 is_file，断链 .gd 计入目标集
    （读侧静默失败）；单源取 is_file 口径（gdself 旧形同）。方向：断链
    文件不是真实源，不再进集合。"""
    root = _tree(tmp_path, {"real.gd": "extends Node\n"})
    (root / "broken.gd").symlink_to(root / "missing.gd")
    new_rels = [rel for _p, rel in gdscan.iter_project_sources(root)]
    assert new_rels == ["real.gd"]
    old_channel_names = [p.name for p in _old_channel_iter_sources(str(root))]
    assert "broken.gd" in old_channel_names
    old_gdself_rels = [rel for _p, rel in _old_gdself_iter_sources(root)]
    assert old_gdself_rels == ["real.gd"]


def test_read_project_godot_tolerant(tmp_path):
    """裁决漂移⑤：project.godot 非 UTF-8 字节——gdself 旧读取通道
    （严格 utf-8）会抛 UnicodeDecodeError 使 build_index 整体失败；
    单源取 errors="replace"（beacon 同款），可解析条目照常识别。"""
    pg = tmp_path / "project.godot"
    pg.write_bytes(
        b"\xff\xfe garbage \xff\n[autoload]\n"
        b'EventBus="res://autoload/event_bus.gd"\n')
    text = gdscan.read_project_godot(tmp_path)
    assert gdscan.parse_autoloads(text) == {
        "EventBus": "res://autoload/event_bus.gd"}
    with pytest.raises(UnicodeDecodeError):
        pg.read_text(encoding="utf-8")


def test_autoload_res_map_parity(tmp_path):
    """beacon 投影 {res://路径→单例名} 与旧实现全量一致；文件缺失 → 空。"""
    root = _tree(tmp_path, {})
    (root / "project.godot").write_text(
        AUTOLOAD_TEXTS["standard"], encoding="utf-8")
    assert gdscan.autoload_res_map(str(root)) == {
        "res://autoload/event_bus.gd": "EventBus",
        "res://autoload/time_service.gd": "TimeService",
    }
    assert _old_beacon_autoload_entries(
        (root / "project.godot").read_text(encoding="utf-8")) \
        == gdscan.autoload_res_map(str(root))
    empty = tmp_path / "no_pg"
    empty.mkdir()
    assert gdscan.autoload_res_map(str(empty)) == {}


def test_ident_regex_parity():
    """标识符 token 正则与 gdself/channel_router 旧形一致（同一模式）。"""
    text = "var snake_case = ClassName2.func_x(_private)"
    assert gdscan.IDENT_RE.findall(text) \
        == re.compile(r"[A-Za-z_]\w*").findall(text)


# ─────────── 漂移②b 下游成立：channel_router 消费方行为（复核返修） ──────
#
# 枚举收口到 casefold 后，引用图、census 目标面与场景持有判定必须同口径
# 贯穿——否则 `.GD` 被按资源文件处理、`.TSCN/.TRES` 场景持有者漏判
# closure_scene_cached 冷通道理由（R-DW4 语义在大小写树上被绕过）。


def test_uppercase_gd_class_name_edge_reaches_graph(tmp_path):
    """`.GD` 的顶层 class_name 进入声明表，裸名使用构成引用边（窄返修前
    该文件被按资源文件处理，声明与裸名边双双丢失）。"""
    root = _tree(tmp_path, {
        "Upper.GD": "class_name UpperThing\nextends Node\n",
        "main.gd": "extends Node\nvar x = UpperThing.new()\n",
    })
    graph = channel_router.build_reference_graph(str(root))
    assert "res://main.gd" in graph.get("res://Upper.GD", set())


def test_uppercase_gd_referenced_by_literal_reaches_graph(tmp_path):
    """`.GD` 作为 preload 字面量目标的引用边成立（不经 class_name）。"""
    root = _tree(tmp_path, {
        "Upper.GD": "extends Node\n",
        "main.gd": 'extends Node\nvar s = preload("res://Upper.GD")\n',
    })
    graph = channel_router.build_reference_graph(str(root))
    assert "res://main.gd" in graph.get("res://Upper.GD", set())


def test_uppercase_gd_is_census_target(tmp_path):
    """census 目标面含 `.GD`（窄返修前被排除在 targets 外）。"""
    root = _tree(tmp_path, {
        "Upper.GD": "extends Node\n",
        "main.gd": "extends Node\n",
    })
    census = channel_router.route_project_census(str(root))
    targets = {d["target"] for d in census["decisions"]}
    assert targets == {"res://Upper.GD", "res://main.gd"}


def test_uppercase_tscn_scene_holder_routes_cold(tmp_path):
    """`.TSCN` 场景持有者触发 closure_scene_cached 冷通道理由（R-DW4：
    场景持有者全路由冷；窄返修前大小写敏感 endswith 漏判 → worker 误判）。"""
    root = _tree(tmp_path, {
        "holder.gd": "extends Node\n",
        "Scene.TSCN": (
            '[gd_scene load_steps=2 format=3]\n'
            '[ext_resource type="Script" path="res://holder.gd" id="1"]\n'
            '[node name="H" type="Node2D"]\n'
            'script = ExtResource("1")\n'),
    })
    census = channel_router.route_project_census(str(root))
    decision = {d["target"]: d for d in census["decisions"]}["res://holder.gd"]
    assert decision["channel"] == "cold"
    assert any(r.startswith("closure_scene_cached")
               for r in decision["reasons"])
