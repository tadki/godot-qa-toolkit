"""SEE-1773 lint 规则 E 家族用例（实现见 lint_rules_see1773.py 模块说明）。

固定骨架照 S8/L 家族：真实树正门（带扫描域在场断言）→ 合成负对照
（计数 + 文案子串）→ 登记/豁免卫生自检。
"""

import ast  # gazelle:include_dep //:cat_src_all_info

from tests.unit import lint_parse_cache as _CACHE
from tests.unit.lint_rules_see1773 import (
    env_switch_registry_offenders,
    env_write_points,
    mutable_state_offenders,
    src_files,
)


def test_e1_real_tree_zero_write_points():
    """真实树正门（SEE-1836-s3 §SPEC-011 零容忍）：src 全树 os.environ
    写点（赋值/删除/update/pop/setdefault/clear，任意键名）为零。
    扫描域自检：关键文件（cli.py / gutexec/paths.py / gutexec/
    godot_bin_slot.py）必须在扫描集合内——门失效（扫描域缩水）时本测
    自检变红而非假绿。"""
    files = src_files()
    rels = {rel for rel, _t in files}
    for must in ("src/godot_qa_toolkit/cli.py",
                 "src/godot_qa_toolkit/gutexec/paths.py",
                 "src/godot_qa_toolkit/gutexec/godot_bin_slot.py"):
        assert must in rels, f"扫描域失效：{must} 不在扫描集合"
    assert env_switch_registry_offenders(files) == []


def test_e1_real_tree_godot_bin_write_absent():
    """在场断言（退役态）：GQT_GODOT_BIN 在 src 全树无任何写点——覆盖
    改经 godot_bin_slot 会话槽（paths.py 写回与 cli 保存恢复均已退役）。"""
    files = src_files()
    all_keys = {key for _rel, tree in files
                for _n, key in env_write_points(tree)}
    assert "GQT_GODOT_BIN" not in all_keys
    assert all_keys == set(), all_keys


def test_e1_shared_cache_path_matches_direct_parse(tmp_path):
    """负例组（SEE-1831 复核②留痕）：经共享缓存解析
    （lint_parse_cache.parse_file，真实树门禁同路）与直接 ast.parse 的
    E1 写点判定逐项相等——覆盖 ``os.environ`` 与 ``[`` 之间的空格/
    括号/换行续行三种语法树可判而标点相邻判据会漏的写法，连同别名、
    常量间接取键与 ``setdefault`` 各写临时文件断言写点被找到。预筛
    只允许标识符级必要条件（``environ``）。"""
    cases = {
        "adjacent": 'import os\n\n\ndef w():\n'
                    '    os.environ["GQT_X"] = "1"\n',
        "space": 'import os\n\n\ndef w():\n'
                 '    os.environ ["GQT_S"] = "1"\n',
        "paren": 'import os\n\n\ndef w():\n'
                 '    (os.environ)["GQT_P"] = "1"\n',
        "continuation": 'import os\n\n\ndef w():\n'
                        '    os.environ \\\n        ["GQT_C"] = "1"\n',
        "alias": 'import os as _o\n\n\ndef w():\n'
                 '    _o.environ["GQT_A"] = "1"\n',
        "const": 'import os\n\nENV_K = "GQT_K"\n\n\ndef w():\n'
                 '    os.environ[ENV_K] = "1"\n',
        "setdefault": 'import os\n\n\ndef w():\n'
                      '    os.environ.setdefault("GQT_D", "1")\n',
        "del-form": 'import os\n\n\ndef w():\n'
                    '    del os.environ["GQT_DEL"]\n',
        "pop": 'import os\n\n\ndef w():\n'
               '    os.environ.pop("GQT_POP", None)\n',
        "update": 'import os\n\n\ndef w():\n'
                  '    os.environ.update({"GQT_U": "1"})\n',
        "clear": 'import os\n\n\ndef w():\n    os.environ.clear()\n',
        "non-gqt": 'import os\n\n\ndef w():\n'
                   '    os.environ["MY_TOOL_PATH"] = "x"\n',
    }
    paths = {}
    for stem, code in cases.items():
        p = tmp_path / f"tmp_e1_{stem}.py"
        p.write_text(code, encoding="utf-8")
        paths[stem] = (p, code)
    expect = {"GQT_X", "GQT_S", "GQT_P", "GQT_C", "GQT_A", "GQT_K",
              "GQT_D", "GQT_DEL", "GQT_POP", "<environ>",
              "MY_TOOL_PATH"}
    found: set = set()
    for stem, (p, code) in paths.items():
        rel = f"tests/unit/tmp_e1_{stem}.py"
        via_cache = env_write_points(_CACHE.parse_file(p, rel))
        direct = env_write_points(ast.parse(code))
        assert via_cache == direct, (stem, via_cache, direct)
        found.update(key for _n, key in via_cache)
    assert found == expect, found


def _clean_bg_file():
    """干净背景文件（零容忍隔离：违规文件单独传入即可判定）。"""
    return ("src/godot_qa_toolkit/gutexec/engine.py", ast.parse("import os\n"))


def test_e1_new_env_write_is_red():
    """负例（SEE-1836-s3 §SPEC-011 零容忍）：src 任何 os.environ 写点
    即红，文案点名键与位置并写明零容忍口径。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("import os\n\n\ndef probe():\n"
            "    os.environ[\"GQT_NEW_SWITCH\"] = \"1\"\n")
    hits = env_switch_registry_offenders(
        [_clean_bg_file(), (rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert rel in hits[0]
    assert "GQT_NEW_SWITCH" in hits[0]
    assert "零容忍" in hits[0]


def test_e1_const_indirection_write_is_red():
    """负例：经模块级常量回溯的写点同样命中（防 _ENV_X = "GQT_..." 绕过）。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("import os\n\n_ENV_NEW = \"GQT_NEW_SWITCH\"\n\n\n"
            "def probe():\n    os.environ[_ENV_NEW] = \"1\"\n")
    hits = env_switch_registry_offenders(
        [_clean_bg_file(), (rel, ast.parse(code))])
    assert len(hits) == 1 and "GQT_NEW_SWITCH" in hits[0], hits


def test_e1_del_pop_update_clear_all_red():
    """负例（零容忍全形态）：del / pop / update / clear 删除与合并形态
    与赋值、setdefault 同判——§SPEC-010 grep 口径全覆盖。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    forms = (
        "import os\n\n\ndef probe():\n"
        "    del os.environ[\"GQT_NEW_SWITCH\"]\n",
        "import os\n\n\ndef probe():\n"
        "    os.environ.pop(\"GQT_NEW_SWITCH\", None)\n",
        "import os\n\n\ndef probe():\n"
        "    os.environ.update({\"GQT_NEW_SWITCH\": \"1\"})\n",
        "import os\n\n\ndef probe():\n    os.environ.clear()\n",
        "import os\n\n\ndef probe():\n"
        "    os.environ.setdefault(\"GQT_NEW_SWITCH\", \"1\")\n",
    )
    for code in forms:
        hits = env_switch_registry_offenders(
            [(rel, ast.parse(code))])
        assert len(hits) == 1, (code, hits)
        assert "零容忍" in hits[0]


def test_e1_reads_and_subprocess_env_are_clean():
    """正例（合法用法零命中）：读外部传入配置、构造子进程 env 字典均
    不在写点判定面（§SPEC-011 正例白名单）。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("import os\n\n\ndef read():\n"
            "    return os.environ.get(\"GQT_GODOT_BIN\", \"\")\n\n\n"
            "def child_env():\n"
            "    env = dict(os.environ)\n"
            "    env[\"XDG_DATA_HOME\"] = \"/tmp/x\"\n"
            "    return env\n")
    assert env_switch_registry_offenders(
        [(rel, ast.parse(code))]) == []


def test_e1_non_gqt_keys_in_scope_after_zero_tolerance():
    """负例（零容忍扩键）：非 GQT_ 前缀写点同样判红——任意键名均属
    进程级环境写点（SEE-1836-s3 §SPEC-011）。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("import os\n\n\ndef probe():\n"
            "    os.environ[\"MY_TOOL_PATH\"] = \"x\"\n")
    hits = env_switch_registry_offenders(
        [_clean_bg_file(), (rel, ast.parse(code))])
    assert len(hits) == 1 and "MY_TOOL_PATH" in hits[0], hits


def test_e2_real_tree_registry_consistent():
    """真实树正门：src 全树模块级可变状态（写点通道）与登记表双向一致。"""
    from tests.unit.lint_rules_see1773 import (
        _MUTABLE_STATE_REGISTRY, module_state_candidates)
    files = src_files()
    cands = module_state_candidates(files)
    assert ("src/godot_qa_toolkit/mutation/runner.py", "_ACTIVE_ENV") \
        in cands, "扫描域失效：runner._ACTIVE_ENV 未被写点通道捕获"
    assert ("src/godot_qa_toolkit/mutation/baseline.py",
            "_BASELINE_FAILURE_REASONS") in cands
    assert mutable_state_offenders(files) == []


def test_e2_new_global_state_is_red():
    """负例：新模块 global 写的模块级状态未登记即红，文案点名符号。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("_NEW_STATE = None\n\n\n"
            "def probe():\n"
            "    global _NEW_STATE\n"
            "    _NEW_STATE = {}\n")
    hits = mutable_state_offenders(src_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1 and "_NEW_STATE" in hits[0], hits


def test_e2_mutating_call_is_red():
    """负例：模块级容器的原地变更（append）即状态，未登记红。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("_ACC: list = []\n\n\n"
            "def probe(x):\n"
            "    _ACC.append(x)\n")
    hits = mutable_state_offenders(src_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1 and "_ACC" in hits[0], hits


def test_e2_cross_module_attr_store_is_red_on_target():
    """负例：跨模块属性 Store（runner_dryrun 形态）判定落目标模块。"""
    target = ("src/godot_qa_toolkit/mutation/fake_runner_x.py",
              ast.parse("_FACE_MAP: dict = {}\n\n\ndef read():\n"
                        "    return _FACE_MAP\n"))
    writer = ("src/godot_qa_toolkit/mutation/fake_writer_x.py",
              ast.parse("def bind():\n"
                        "    from . import fake_runner_x as _rm\n"
                        "    _rm._FACE_MAP = {}\n"))
    hits = mutable_state_offenders(src_files() + [target, writer])
    assert len(hits) == 1, hits
    assert "fake_runner_x.py" in hits[0] and "_FACE_MAP" in hits[0]


def test_e2_alias_attr_write_not_attributed_to_same_named_module():
    """负例（SEE-1831 复核「规则语义收紧」，正例对照见上一条测试）：
    别名指向 M1 的属性写只记 M1，不记到恰好同模块级名的 M2 头上——
    原逐目标枚举会把 M2 一并误记；收紧判据与真实树零差异留痕见
    《测试改钉/适配台账》。"""
    target = ("src/godot_qa_toolkit/mutation/fake_m1.py",
              ast.parse("_ATTR: dict = {}\n\n\ndef read():\n"
                        "    return _ATTR\n"))
    same_name = ("src/godot_qa_toolkit/measurement/fake_m2.py",
                 ast.parse("_ATTR: dict = {}\n"))
    writer = ("src/godot_qa_toolkit/mutation/fake_writer_y.py",
              ast.parse("def bind():\n"
                        "    from . import fake_m1 as _a\n"
                        "    from ..measurement import fake_m2 as _b\n"
                        "    _a._ATTR = {}\n"))
    hits = mutable_state_offenders(src_files() + [target, same_name, writer])
    assert len(hits) == 1, hits
    assert "fake_m1.py" in hits[0] and "_ATTR" in hits[0]


def test_e2_constant_containers_are_clean():
    """正例：无写点的模块级容器/常量（变异表、__all__、frozenset）不判。"""
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ('__all__ = ["probe"]\n'
            "_TABLE = {'a': 1, 'b': 2}\n"
            "_EXCLUDED = {'.git', '.qa-cache'}\n"
            "_LIMIT = 20\n"
            "def probe(x):\n"
            "    return _TABLE.get(x) in _EXCLUDED or x == _LIMIT\n")
    assert mutable_state_offenders(src_files() + [(rel, ast.parse(code))]) == []


def test_e2_stale_registry_entry_is_red():
    """负例：登记条目在树上消失即红（陈旧条目）。"""
    from tests.unit.lint_rules_see1773 import (
        mutable_state_offenders, _MUTABLE_STATE_REGISTRY)
    ghost = dict(_MUTABLE_STATE_REGISTRY)
    ghost["src/godot_qa_toolkit/ghost_mod.py"] = {"_GHOST": "不存在"}
    import tests.unit.lint_rules_see1773 as lr
    saved = lr._MUTABLE_STATE_REGISTRY
    lr._MUTABLE_STATE_REGISTRY = ghost
    try:
        hits = mutable_state_offenders(src_files())
    finally:
        lr._MUTABLE_STATE_REGISTRY = saved
    assert len(hits) == 1 and "_GHOST" in hits[0], hits


def test_e3_real_tree_single_holder():
    """真实树正门：持有者与退役兼容别名在场、无第四个 GUT 诊断累积面。"""
    from tests.unit.lint_rules_see1773 import gut_ledger_offenders
    assert gut_ledger_offenders(src_files()) == []


def test_e3_fourth_accumulation_surface_is_red():
    """负例：新模块的第四个 GUT 诊断累积面即红，文案点名持有者。"""
    from tests.unit.lint_rules_see1773 import gut_ledger_offenders
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("_FOURTH_GUT_DIAGNOSTICS: list = []\n\n\n"
            "def probe(d):\n"
            "    _FOURTH_GUT_DIAGNOSTICS.append(d)\n")
    hits = gut_ledger_offenders(src_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert "_FOURTH_GUT_DIAGNOSTICS" in hits[0]
    assert "diagnostics_ledger" in hits[0]


def test_e3_attribution_ledger_not_in_scope():
    """正例：非 GUT 诊断面的 LEDGER（truth_select 的 attribution 台账）
    不在 E3 扫描域——归 E2 状态登记管，不判第四面。"""
    from tests.unit.lint_rules_see1773 import gut_ledger_offenders
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    code = ("_LEDGER: list = []\n\n\n"
            "def probe(d):\n"
            "    _LEDGER.append(d)\n")
    assert gut_ledger_offenders(src_files() + [(rel, ast.parse(code))]) == []


def test_e3_stale_alias_entry_is_red():
    """负例：登记别名在树上消失（摘 from-import）即红（陈旧条目）。"""
    from tests.unit.lint_rules_see1773 import (
        gut_ledger_offenders, _GUT_LEDGER_REGISTRY)
    import tests.unit.lint_rules_see1773 as lr
    ghost = set(_GUT_LEDGER_REGISTRY) | {
        ("src/godot_qa_toolkit/mutation/ghost_mod.py", "_LAST_GUT_DIAGNOSTICS")}
    saved = lr._GUT_LEDGER_REGISTRY
    lr._GUT_LEDGER_REGISTRY = ghost
    try:
        hits = gut_ledger_offenders(src_files())
    finally:
        lr._GUT_LEDGER_REGISTRY = saved
    assert len(hits) == 1 and "ghost_mod.py" in hits[0], hits
