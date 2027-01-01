"""SEE-1836 硬化用例：E1 / E2 lint 形态与 L3 799/800 行数门判别力补强。

落点说明（目标82 / 目标84）：
- 全部为行为断言，调用规则模块公开函数（输入合成 ``(rel, AST)``、行数对或
  临时文件，输出 offenders / 写点 / 候选字典），不引用任何 ``src/`` 私有符号，
  不改任何基线 JSON，不新增 ``real_godot`` 标记。
- 本文件 ≤18 条、不登记条数基线；列入 ``SCAN_TEST_LABELS`` 仅为
  ``py_line_counts()`` 在 Bazel runfiles 内可见 src/tests 全树。
"""

import ast  # gazelle:include_dep //:cat_src_all_info,//:cat_tests_all_info
from pathlib import Path

from tests.unit import lint_parse_cache as _CACHE
from tests.unit.lint_rules_see1772 import file_length_offenders, py_line_counts
from tests.unit.lint_rules_see1773 import (
    env_switch_registry_offenders,
    env_write_points,
    module_state_candidates,
    mutable_state_offenders,
)

_REL = "src/godot_qa_toolkit/x/hard_probe_mod.py"


# ─────────────────────── E1 写点形态与聚合（目标82 + 目标84） ───────────────────────


def test_e1_goal84_known_limit_augassign_and_alias_unjudged():
    """目标84 已知限制钉（代码审查 L-11）：E1 当前不识别 ``os.environ |= {...}``
    与经别名引用的写入（``e = os.environ; e[...] = ...`` 等）。

    本钉显式断言这些形态当前判 ``[]``（写点列表与 E1 offenders 均为空）。
    若将来扩展 E1 识别其中任一形态，本钉立即变红，提醒同步更新本钉与
    §SPEC-011 已知限制说明；``src/`` 当前零此类写法（真实树零写点正门另守）。
    """
    cases = (
        'import os\nos.environ |= {"GQT_AUG": "1"}\n',
        'import os\n\ndef w():\n    os.environ |= {"GQT_AUG2": "1"}\n',
        'import os\n\ndef w():\n    e = os.environ\n'
        '    e["GQT_ALIAS"] = "1"\n',
        'import os\n\ndef w():\n    e = os.environ\n'
        '    del e["GQT_ALIAS"]\n',
        'import os\n\ndef w():\n    e = os.environ\n'
        '    e.update({"GQT_ALIAS": "1"})\n',
        'import os\n\ndef w():\n    e = os.environ\n'
        '    e.pop("GQT_ALIAS", None)\n',
    )
    for code in cases:
        tree = ast.parse(code)
        assert env_write_points(tree) == [], code
        assert env_switch_registry_offenders([(_REL, tree)]) == [], code


def test_e1_goal84_pins_positive_controls_judged_forms_red():
    """目标84 非恒真正对照：与上面未判形态相邻的已判形态必须判红并给出
    精确 ``(lineno, key)``——证明上一条钉不是因规则函数失效而假绿。"""
    aug_plain = 'import os\n\ndef w():\n    os.environ["GQT_PLAIN"] = "1"\n'
    tree = ast.parse(aug_plain)
    assert env_write_points(tree) == [(4, "GQT_PLAIN")]
    hits = env_switch_registry_offenders([(_REL, tree)])
    assert len(hits) == 1 and "GQT_PLAIN" in hits[0] and "零容忍" in hits[0]

    os_meth = 'import os\nos.environ.pop("GQT_POP_K", None)\n'
    assert env_write_points(ast.parse(os_meth)) == [(2, "GQT_POP_K")]

    non_gqt_alias_recv = 'import os as _o\n_o.environ["GQT_ALIAS_MOD"] = "1"\n'
    assert env_write_points(ast.parse(non_gqt_alias_recv)) == [
        (2, "GQT_ALIAS_MOD")]


def test_e1_non_str_key_and_annotated_module_const(tmp_path):
    """杀 E1-10 / E1-12：非字符串常量键归一为 <environ>；AnnAssign 模块级
    字符串常量 ``_ENV_A: str = "..."`` 参与键名回溯。"""
    non_str = 'import os\n\ndef w():\n    os.environ[123] = "x"\n'
    assert env_write_points(ast.parse(non_str)) == [(4, "<environ>")]
    h1 = env_switch_registry_offenders([(_REL, ast.parse(non_str))])
    assert len(h1) == 1 and "<environ>" in h1[0] and ":L4" in h1[0]

    ann = ('import os\n_ENV_ANN: str = "GQT_ANN_KEY"\n\n\n'
           'def w():\n    os.environ[_ENV_ANN] = "x"\n')
    assert env_write_points(ast.parse(ann)) == [(6, "GQT_ANN_KEY")]
    h2 = env_switch_registry_offenders([(_REL, ast.parse(ann))])
    assert len(h2) == 1 and "GQT_ANN_KEY" in h2[0] and f"{_REL}:L6" in h2[0]

    # 经共享解析缓存读取真实临时文件时同样成立（覆盖 tree_text 非 None 分支）
    p = tmp_path / "ann_mod.py"
    p.write_text(ann, encoding="utf-8")
    assert env_write_points(_CACHE.parse_file(p, _REL)) == [(6, "GQT_ANN_KEY")]


def test_e1_multiple_keys_sorted_lineno_and_full_sites():
    """杀 E1-13/E1-14/E1-15/E1-16：多键聚合按 key 排序全量输出，逐写点行号
    与 sites 的 ``rel:Ln`` 位置段完整保留。"""
    code = ('import os\n\n\ndef w():\n'
            '    os.environ["Z_KEY"] = "1"\n'
            '    os.environ["A_KEY"] = "2"\n'
            '    (os.environ)["Z_KEY"] = "3"\n')
    tree = ast.parse(code)
    assert sorted(env_write_points(tree)) == [
        (5, "Z_KEY"), (6, "A_KEY"), (7, "Z_KEY")]

    hits = env_switch_registry_offenders([(_REL, tree)])
    assert len(hits) == 2, hits
    assert hits[0].startswith(f"{_REL}:L6: ")
    assert "A_KEY" in hits[0] and "Z_KEY" not in hits[0]
    assert hits[1].startswith(f"{_REL}:L5")
    assert f"{_REL}:L7" in hits[1]
    assert "Z_KEY" in hits[1] and "A_KEY" not in hits[1]


def test_e1_non_os_receiver_and_copied_env_mutations_clean():
    """正例边界：非 os 接收者的 ``.environ`` 属性、以及 ``dict(os.environ)``
    复制后本地 env 字典的 pop/update/clear 都不属进程级 os.environ 写点。"""
    code = (
        "import os\n\n\ndef f(cfg, self_like):\n"
        "    cfg.environ['X'] = '1'\n"
        "    self_like.environ.pop('Y', None)\n"
        "    env = dict(os.environ)\n"
        "    env.pop('Z', None)\n"
        "    env.update({'K': '1'})\n"
        "    env.clear()\n"
        "    return os.environ.get('READ_OK')\n"
    )
    assert env_write_points(ast.parse(code)) == []
    assert env_switch_registry_offenders([(_REL, ast.parse(code))]) == []


def test_e1_cached_tree_prefilter_matches_direct_alias(tmp_path):
    """预筛一致性补充：不含字面 ``os.environ`` 子串但含 ``_o.environ`` 的缓存
    解析树同样命中，与直接 ast.parse 一致。"""
    code = 'import os as _o\n_o.environ["K_ALIAS"] = "1"\n'
    p = tmp_path / "cached_alias.py"
    p.write_text(code, encoding="utf-8")
    via_cache = env_write_points(_CACHE.parse_file(p, _REL))
    assert via_cache == env_write_points(ast.parse(code))
    assert via_cache == [(2, "K_ALIAS")]


# ─────────────────────── E2 模块级可变状态写点通道 ───────────────────────


def test_e2_augassign_name_and_subscript_store_candidates():
    """杀 E2-04：模块级列表 ``+=``（AugAssign Name，无 global 声明）与下标
    Store ``d[k] = v`` 均构成写点使模块赋值名进入候选，行号取模块首赋值行。"""
    rel = "src/godot_qa_toolkit/x/aug_mod.py"
    code = ("_AUG: list = []\n"
            "_SUB = {}\n"
            "\n\n"
            "def mutate(v):\n"
            "    _AUG += [v]\n"
            "    _SUB['k'] = v\n")
    cands = module_state_candidates([(rel, ast.parse(code))])
    assert cands == {(rel, "_AUG"): 1, (rel, "_SUB"): 2}, cands


def test_e2_cross_module_bare_import_call_and_augassign():
    """杀 E2-06/E2-07/E2-08：裸 ``import godot_qa_toolkit... as m`` 别名下的
    跨模块 ``m._BUF.append(...)`` 与 ``m._CNT += ...``（含绝对 from-import
    别名）都归属到目标模块的 (文件, 名字) 候选。"""
    t_rel = "src/godot_qa_toolkit/mutation/fake_xmod_target.py"
    w1_rel = "src/godot_qa_toolkit/mutation/fake_xmod_w1.py"
    w2_rel = "src/godot_qa_toolkit/mutation/fake_xmod_w2.py"
    target = (t_rel, ast.parse("_BUF: list = []\n_CNT = 0\n"))
    w1 = (w1_rel, ast.parse(
        "import godot_qa_toolkit.mutation.fake_xmod_target as m1\n\n\n"
        "def add(x):\n    m1._BUF.append(x)\n"))
    w2 = (w2_rel, ast.parse(
        "from godot_qa_toolkit.mutation import fake_xmod_target as m2\n\n\n"
        "def inc():\n    m2._CNT += 1\n"))
    cands = module_state_candidates([target, w1, w2])
    assert cands == {(t_rel, "_BUF"): 1, (t_rel, "_CNT"): 2}, cands


def test_e2_if_body_and_finally_module_scope_assigns():
    """杀 E2-10/E2-11：模块级 ``if`` 体与 ``try/finally`` 的 ``finally`` 体内
    的模块赋值同样被识别为模块作用域赋值并进入写点候选。"""
    rel = "src/godot_qa_toolkit/x/scope_mod.py"
    code = ("if True:\n"
            "    _IF_STATE = []\n"
            "\n\n"
            "try:\n"
            "    pass\n"
            "finally:\n"
            "    _FIN_STATE = []\n"
            "\n\n"
            "def use():\n"
            "    _IF_STATE.append(1)\n"
            "    _FIN_STATE.append(2)\n")
    cands = module_state_candidates([(rel, ast.parse(code))])
    assert cands == {(rel, "_IF_STATE"): 2, (rel, "_FIN_STATE"): 8}, cands


def test_e2_unregistered_message_has_exact_lineno_and_name():
    """杀 E2-13：E2 未登记违规文案必须带 ``rel:L<模块赋值行号>`` 前缀并点名
    未登记符号名。"""
    rel = "src/godot_qa_toolkit/mutation/fake_lin_mod.py"
    code = ("_LINE_STATE = 0\n\n\n"
            "def w():\n"
            "    global _LINE_STATE\n"
            "    _LINE_STATE = 1\n")
    hits = mutable_state_offenders([(rel, ast.parse(code))])
    mine = [h for h in hits if "_LINE_STATE" in h]
    assert len(mine) == 1, mine
    assert mine[0].startswith(f"{rel}:L1: "), mine[0]
    assert "未登记" in mine[0]


# ─────────────────────── L3 799/800 行数门边界与真实行数 ───────────────────────


def test_l3_multi_pair_boundary_799_800_801_messages_and_order():
    """杀 L3-03/L3-06：多文件行数对逐个检查（不只看首对），799 绿、800/801/802
    红，文案含真实行数 ``单文件 N 行`` 且保持输入顺序、不含被豁免行。"""
    pairs = [
        ("tests/z_799.py", 799),
        ("src/z_800.py", 800),
        ("tests/a_801.py", 801),
        ("src/m_802.py", 802),
    ]
    hits = file_length_offenders(pairs)
    assert len(hits) == 3, hits
    assert "z_799.py" not in "".join(hits)
    assert "z_800.py" in hits[0] and "单文件 800 行" in hits[0]
    assert "a_801.py" in hits[1] and "单文件 801 行" in hits[1]
    assert "m_802.py" in hits[2] and "单文件 802 行" in hits[2]
    assert file_length_offenders([("a.py", 0), ("b.py", 799)]) == []


def test_l3_py_line_counts_scans_both_roots_and_real_counts(tmp_path):
    """杀 L3-04/L3-05：``py_line_counts()`` 同时覆盖 ``src/`` 与 ``tests/``
    真实文件且返回真实非零行数（非恒 0）；并用临时文件贯通「文件 → 行数 →
    799/800 门」链。"""
    pairs = py_line_counts()
    d = dict(pairs)
    assert len(pairs) == len(d) and len(pairs) > 500
    for must in ("src/godot_qa_toolkit/cli.py",
                 "src/godot_qa_toolkit/gutexec/godot_bin_slot.py",
                 "tests/unit/test_atomization_lint_see1772.py",
                 "tests/unit/test_atomization_lint_frozen_see1836.py"):
        assert must in d, must
        assert d[must] > 20, (must, d[must])

    f799 = tmp_path / "f799.py"
    f800 = tmp_path / "f800.py"
    f799.write_text("pass\n" * 799, encoding="utf-8")
    f800.write_text("pass\n" * 800, encoding="utf-8")
    n799, n800 = _CACHE.line_count(f799), _CACHE.line_count(f800)
    assert (n799, n800) == (799, 800)
    b_hits = file_length_offenders([
        ("tests/f799.py", n799), ("tests/f800.py", n800)])
    assert len(b_hits) == 1 and "f800.py" in b_hits[0]
