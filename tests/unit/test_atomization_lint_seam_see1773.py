"""SEE-1773 §SPEC-002 lint E4a–E4c 用例（实现见 lint_rules_see1773_seam.py
模块说明）。固定骨架照 E1–E3：真实树正门（带扫描域在场断言）→ 合成负
对照（计数 + 文案子串）→ 登记/基线卫生自检。
"""

import ast  # gazelle:include_dep //:cat_benchmarks_all_info,//:cat_src_all_info,//:cat_tests_all_info

from tests.unit.lint_rules_see1773_seam import (
    _LANE_ISOLATION_ALLOW,
    lane_isolation_offenders,
    lane_syspath_offenders,
    load_baseline,
    seam_baseline_offenders,
    seam_reference_counts,
    tests_files,
)


def test_e4a_real_tree_matches_baseline():
    """真实树正门：tests 全树四通道私有引用与基线完全一致。"""
    files = tests_files()
    counts = seam_reference_counts(files)
    assert counts, "扫描域失效：tests 树零引用事件"
    assert seam_baseline_offenders(files) == []


def test_e4a_new_private_reference_is_red():
    """负例：新测试文件对 src 私有符号的引用未登记基线即红。"""
    rel = "tests/unit/test_newmod_x.py"
    code = ("from godot_qa_toolkit.mutation.runner import _ACTIVE_ENV\n\n\n"
            "def probe():\n    return _ACTIVE_ENV\n")
    hits = seam_baseline_offenders(tests_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert rel in hits[0] and "_ACTIVE_ENV" in hits[0]
    assert "E4a" in hits[0]


def test_e4a_count_rise_is_red_and_drop_prompts_shrink():
    """负例+卫生：同键引用计数上升即红；下降允许但提示摘基线值。"""
    key = "tests/unit/test_see1606_h1_hardener.py" \
        "|godot_qa_toolkit.mutation.runner|_run_gut_on_project"
    baseline = load_baseline()
    assert key in baseline, "在场断言：基线键形态"
    base = baseline[key]
    files = tests_files()
    cur = seam_reference_counts(files).get(
        ("tests/unit/test_see1606_h1_hardener.py",
         "godot_qa_toolkit.mutation.runner", "_run_gut_on_project"), 0)
    assert cur >= 1, "在场断言：真实引用计数"
    risen = dict(baseline)
    risen[key] = max(cur - 1, 0)  # 基线低于真实计数 → 上升红
    hits = seam_baseline_offenders(files, baseline=risen)
    assert any("上升" in h for h in hits), hits
    shrunk = dict(baseline)
    shrunk[key] = cur + 1  # 基线高于真实计数 → 卫生提示摘值
    hits2 = seam_baseline_offenders(files, baseline=shrunk)
    assert any("下降" in h and "摘除" in h for h in hits2), hits2


def test_e4a_stale_baseline_key_is_red():
    """负例：基线条目在树上已无引用即红（陈旧条目）。"""
    baseline = load_baseline()
    ghost = dict(baseline)
    ghost["tests/unit/ghost_x.py|godot_qa_toolkit.mutation.runner|_gone"] = 1
    hits = seam_baseline_offenders(tests_files(), baseline=ghost)
    assert any("ghost_x.py" in h and "陈旧" in h for h in hits), hits


def test_e4b_real_tree_matches_allowlist():
    """真实树正门：unit 车道跨车道引用与登记完全一致。"""
    files = tests_files()
    assert lane_isolation_offenders(files) == []
    assert _LANE_ISOLATION_ALLOW, "在场断言：登记非空"


def test_e4b_new_cross_lane_import_is_red():
    """负例：unit 车道新 import integration 驱动即红。"""
    rel = "tests/unit/test_newmod_x.py"
    code = "from tests.integration.run_see1589_e2e import _summary\n\n\n" \
           "def probe():\n    return _summary\n"
    hits = lane_isolation_offenders(tests_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert rel in hits[0] and "run_see1589_e2e" in hits[0]
    assert "E4b" in hits[0]


def test_e4c_new_redundant_syspath_is_red():
    """负例：integration pytest 收集面内新增 sys.path 插 tests/unit 即红
    （conftest 已全局插入，E4c 守未来新增冗余）。"""
    rel = "tests/integration/test_newmod_x.py"
    code = ("import sys\nfrom pathlib import Path\n\n\n"
            "def prep():\n"
            "    sys.path." "insert(0, str(Path(__file__).parent.parent\n"
            "                              / 'unit'))\n")
    hits = lane_syspath_offenders(tests_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert rel in hits[0] and "E4c" in hits[0]


def test_e4b_stale_allowlist_entry_is_red(monkeypatch):
    """负例：E4b 登记条目在树上已无引用即红（陈旧条目）——「只减不增」
    的减侧判定方向（SEE-1773 harden M11 存活补强）。"""
    import tests.unit.lint_rules_see1773_seam as seam

    monkeypatch.setattr(
        seam, "_LANE_ISOLATION_ALLOW",
        set(seam._LANE_ISOLATION_ALLOW)
        | {("tests/unit/ghost_lane_x.py", "run_ghost_lane")})
    hits = lane_isolation_offenders(tests_files())
    assert len(hits) == 1, hits
    assert "ghost_lane_x.py" in hits[0] and "run_ghost_lane" in hits[0]
    assert "陈旧" in hits[0]


def test_e4c_stale_allowlist_entry_is_red(monkeypatch):
    """负例：E4c 登记条目在树上已无对应 sys.path 插入即红（陈旧条目）
    ——「只减不增」的减侧判定方向（SEE-1773 harden M13 存活补强）。"""
    import tests.unit.lint_rules_see1773_seam as seam

    monkeypatch.setattr(
        seam, "_LANE_SYSPATH_ALLOW",
        set(seam._LANE_SYSPATH_ALLOW)
        | {("tests/integration/ghost_path_x.py", "tests/unit")})
    hits = lane_syspath_offenders(tests_files())
    assert len(hits) == 1, hits
    assert "ghost_path_x.py" in hits[0]
    assert "陈旧" in hits[0]
