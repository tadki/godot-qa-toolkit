"""§SPEC-059 手写数字钉就地登记有效性判别测试（≤18 条）。

不依赖任何集中登记文件：每个钉在自己源码行尾带 ``# pin: <类>: <理由>`` 注解，
审计器直接读源码注解判定。覆盖 Spec ①②③⑤⑥ 的逐条判红与正面对照。
"""
from __future__ import annotations  # gazelle:include_dep //:cat_tools_all_info,//:cat_tests_all_info,//:cat_src_all_info

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO = Path(__file__).parent.parent.parent

AUDIT_PATH = REPO / "tools" / "lint" / "see1825_pin_audit.py"
REGEN_PATH = REPO / "tools" / "lint" / "see1825_ratchet_regenerate.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def audit_mod():
    return _load("see1825_pin_audit_spec059", AUDIT_PATH)


@pytest.fixture(scope="module")
def regen_mod():
    return _load("see1825_ratchet_regen_spec059", REGEN_PATH)


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _ann(reason: str, cls: str = "implementation-behavior") -> str:
    return f"  # pin: {cls}: {reason}"


_BASE_SRC = (
    "MAX_RENEW_WINDOWS = 12{ann0}\n"
    "def collect_renew(names):\n"
    "    return len(names)\n"
    "def test_renew_counts(renew):\n"
    "    assert len(renew) == 9{ann1}\n"
)


def _two_pin_src(a0=True, a1=True) -> str:
    r0 = "MAX_RENEW_WINDOWS 约束续新窗口的上限数量" if a0 else None
    r1 = "renew 列表固定输入下收集长度恰好是九" if a1 else None
    ann0 = _ann(r0) if r0 else ""
    ann1 = _ann(r1) if r1 else ""
    return _BASE_SRC.format(ann0=ann0, ann1=ann1)


# ── Spec ①：就地注解、未登记判红（含同文件第二个同类钉）、不碰其它文件 ──

def test_fully_annotated_pins_pass_and_emit_inventory(audit_mod, tmp_path):
    root = tmp_path / "ok"
    _write(root, "tests/test_a.py", _two_pin_src())
    res = audit_mod.audit(root, check_baselines=False)
    assert res["ok"] is True, res["violations"]
    assert res["unregistered_count"] == 0
    inv = [i for i in res["inventory"] if i["kind"] != "ratchet-baseline"]
    assert len(inv) == 2
    for item in inv:
        assert item["position"].startswith("tests/test_a.py:")
        assert item["category"] == "implementation-behavior"
        assert item["reason"] and len(item["reason"]) >= 12
        assert item["registered"] is True
    assert res["未登记"] == 0 and res["理由无效"] == 0


def test_unannotated_pin_is_red_and_second_same_kind_not_hidden(audit_mod, tmp_path):
    root = tmp_path / "second"
    # 同文件两个 len-assert（第二个同类钉）：只注解第一个
    src = (
        "def pick(rows):\n"
        "    assert len(rows) == 10"
        + _ann("rows 列表首项筛选长度阈值是十条") + "\n"
        "    assert len(rows) == 11\n"
    )
    _write(root, "tests/test_two.py", src)
    res = audit_mod.audit(root, check_baselines=False)
    assert res["ok"] is False
    la = [i for i in res["inventory"] if i["kind"] == "len-assert"]
    assert len(la) == 2, "同文件两个同类断言都必须出现在盘点清单（不得合并隐藏）"
    unreg = res["violations"]["unregistered"]
    assert len(unreg) == 1
    expected_line = next(i for i, l in enumerate(src.splitlines(), 1)
                         if l.strip() == "assert len(rows) == 11")
    assert unreg[0]["position"] == f"tests/test_two.py:{expected_line}"
    assert res["未登记"] == 1


def test_add_and_remove_pin_only_touch_its_own_file(audit_mod, tmp_path):
    root = tmp_path / "only_file"
    f_a = root / "tests" / "test_a.py"
    f_b = root / "tests" / "test_b.py"
    _write(root, "tests/test_a.py", "def helper():\n    return 1\n")
    _write(root, "tests/test_b.py", 'OTHER_NOTE = "keep"\n')
    other_before = f_b.read_bytes()
    audit_mod.audit(root, check_baselines=False)
    # 新增无注解钉 → 红
    _write(root, "tests/test_a.py",
           "def helper():\n    return 1\nNEW_LIMIT = 42\n")
    r1 = audit_mod.audit(root, check_baselines=False)
    assert r1["ok"] is False and r1["未登记"] == 1
    # 只改它所在文件补注解 → 绿
    _write(root, "tests/test_a.py",
           "def helper():\n    return 1\nNEW_LIMIT = 42"
           + _ann("NEW_LIMIT 在 helper 之外定义的上限值四十二") + "\n")
    r2 = audit_mod.audit(root, check_baselines=False)
    assert r2["ok"] is True, r2["violations"]
    # 删除该钉（连同注解行）→ 仍绿，其它文件未动
    _write(root, "tests/test_a.py", "def helper():\n    return 1\n")
    r3 = audit_mod.audit(root, check_baselines=False)
    assert r3["ok"] is True
    assert f_b.read_bytes() == other_before


# ── Spec ②：理由自身有效性（长度、占位词、文件锚点、共用句干） ──

@pytest.mark.parametrize("reason", [
    "implementation-behavior",
    "MAX_RENEW_WINDOWS 计数",
    "这条理由写得很长但没有任何本文件依据",
])
def test_invalid_reason_variants_are_red(audit_mod, tmp_path, reason):
    root = tmp_path / "bad_reason"
    src = "MAX_RENEW_WINDOWS = 12" + _ann(reason) + "\n"
    _write(root, "tests/test_r.py", src)
    res = audit_mod.audit(root, check_baselines=False)
    assert res["ok"] is False
    assert res["理由无效"] >= 1
    assert any(v["reason"] == reason for v in res["violations"]["invalid_reason"])
    # Spec ②「少于 12 字」单独核验（合并在本测试内，不增加收集条数）
    _write(root, "tests/test_r.py", "MAX_RENEW_WINDOWS = 12" + _ann("太短") + "\n")
    r_short = audit_mod.audit(root, check_baselines=False)
    assert any("too_short" in v["problems"] and v["reason"] == "太短"
               for v in r_short["violations"]["invalid_reason"]), r_short["violations"]


def test_reason_number_anchor_from_file_is_accepted(audit_mod, tmp_path):
    root = tmp_path / "num_anchor"
    # 理由不含标识符但含本文件数字 42（42 在 MAX_RENEW_WINDOWS 中？换独立数字）
    src = "WINDOW_SIZE = 42\n" + (
        "LIMIT = 37" + _ann("本文件数值 37 对应窗口容量的阈值上限") + "\n")
    _write(root, "tests/test_n.py", src)
    res = audit_mod.audit(root, check_baselines=False)
    # WINDOW_SIZE=42 未注解是正常未登记；这里只断言 LIMIT 行理由本身不判理由无效
    assert not any(v["reason"] == "本文件数值 37 对应窗口容量的阈值上限"
                   for v in res["violations"]["invalid_reason"]), res


def test_shared_reason_skeleton_over_three_is_red_three_is_ok(audit_mod, tmp_path):
    root = tmp_path / "shared"
    lines = ["def check(vals):\n"]
    # 四条理由去掉标识符、数字、标点后句干完全相同（句尾只换英文标识/数字后缀）
    suffixes = ["Alpha", "Beta", "Gamma", "Delta"]
    for i, suf in enumerate(suffixes, 1):
        lines.append(
            f"    assert len(vals) == {8 + i}"
            + _ann(f"vals 固定输入下收集长度与预期窗口一致 {suf}_{i}") + "\n")
    _write(root, "tests/test_s.py", "".join(lines))
    r4 = audit_mod.audit(root, check_baselines=False)
    assert r4["ok"] is False
    assert len(r4["violations"]["shared_reason"]) >= 1
    # 只有三条共用时允许
    _write(root, "tests/test_s.py", "".join(lines[:3]))
    r3 = audit_mod.audit(root, check_baselines=False)
    assert r3["violations"]["shared_reason"] == []
    assert r3["ok"] is True, r3["violations"]


# ── 类别 / 幽灵与退役残留登记 ──

def test_wrong_class_values_are_red(audit_mod, tmp_path):
    root = tmp_path / "wrong_cls"
    src = (
        "COUNT_A = 15" + _ann("COUNT_A 对应分组总数的实现行为取值", "process-derived") + "\n"
        "COUNT_B = 16" + _ann("COUNT_B 对应分组总数的实现行为取值", "M2") + "\n"
        "COUNT_C = 17" + _ann("COUNT_C 不属于棘轮基线却标棘轮", "process-ratchet") + "\n"
    )
    _write(root, "tests/test_c.py", src)
    res = audit_mod.audit(root, check_baselines=False)
    assert res["ok"] is False
    assert len(res["violations"]["wrong_class"]) == 3


def test_orphan_and_retired_leftover_annotations_are_red(audit_mod, tmp_path):
    root = tmp_path / "orphan"
    # 幽灵注解：非钉行（普通赋值 x=1、注释行）残留 # pin 注解；符号已删只剩注解
    src = (
        "x = 1" + _ann("这行根本不是枚举钉却残留了一条登记注解") + "\n"
        "# " + _ann("已删除符号残留的退役登记注解仍然留在文件里")[2:] + "\n"
    )
    _write(root, "tests/test_o.py", src)
    res = audit_mod.audit(root, check_baselines=False)
    assert res["ok"] is False
    assert len(res["violations"]["orphan_annotations"]) == 2


def test_ratchet_baseline_pins_must_be_process_ratchet(audit_mod, tmp_path):
    root = tmp_path / "ratchet_cls"
    _write(root, "tools/lint/see1819_cap_rule.py",
           'BASELINE_RELPATH = "tests/test_count_baseline_see1819.txt"'
           + _ann("收集条数基线文件路径常量与生成器对应", "implementation-behavior") + "\n")
    res = audit_mod.audit(root, check_baselines=False)
    assert res["ok"] is False
    assert any(v["position"].startswith("tools/lint/see1819_cap_rule.py")
               for v in res["violations"]["wrong_class"])
    # 正确标成 process-ratchet 即通过类别检查
    _write(root, "tools/lint/see1819_cap_rule.py",
           'BASELINE_RELPATH = "tests/test_count_baseline_see1819.txt"'
           + _ann("收集条数基线由 see1825_ratchet_regenerate 重算只读比对",
                  "process-ratchet") + "\n")
    res2 = audit_mod.audit(root, check_baselines=False)
    assert res2["violations"]["wrong_class"] == []
    assert res2["violations"]["unregistered"] == []


# ── Spec ③：生成器四条跑通 + 审计只读比对 + 手改基线判红 ──

def test_generator_computes_four_baselines_with_string_keys_no_error(regen_mod, monkeypatch):
    # r3 在 Bazel 沙箱内用桩收集数据（避免嵌套跑 pytest），其余三条真算
    monkeypatch.setattr(regen_mod, "_collect_test_counts",
                        lambda root: {"tests/unit/a.py": 20, "tests/unit/b.py": 5})
    for key in regen_mod.BASELINE_KEYS:
        expected = regen_mod.compute_expected(key, REPO)
        assert isinstance(expected, dict)
        for k, v in expected.items():
            assert isinstance(k, str) and isinstance(v, int) and v > 0
    # 合并逻辑（含 tuple/str 混合回归）四条都必须能产出结构化 diff 且不抛错
    for key in regen_mod.BASELINE_KEYS:
        exp = regen_mod.compute_expected(key, REPO)
        cur = regen_mod.read_current(key, REPO)
        plan = regen_mod.plan_merge(cur, exp, allow_increase=False)
        assert isinstance(plan["merged"], dict)
        assert isinstance(plan["summary"], dict)


def test_generator_documented_command_runs_without_pythonpath():
    # Spec ③：文档命令照写即可运行（不加 PYTHONPATH，不带 sys.path 手工参数）
    for only in ("r1", "r2", "r4"):
        proc = subprocess.run(
            [sys.executable, "tools/lint/see1825_ratchet_regenerate.py",
             "--dry-run", "--only", only],
            cwd=str(REPO), capture_output=True, text=True, timeout=180,
            env={"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"},
        )
        assert proc.returncode == 0, proc.stderr[-1500:]
        doc = json.loads(proc.stdout)
        entry = doc["ratchets"][only]
        assert entry.get("error") is None, entry
        assert isinstance(entry["expected_entries"], int)


def test_audit_readonly_compare_flags_hand_edited_baselines(audit_mod, tmp_path):
    root = tmp_path / "bl"
    cap_rel = "tests/test_count_baseline_see1819.txt"
    orig_txt = "20 tests/unit/a.py\n"
    _write(root, cap_rel, orig_txt)
    expected = {"r3_test_count": {"tests/unit/a.py": 20}}
    # 只比对 r3（keys 参数限定），干净时零不一致且文件字节未改
    r_clean = audit_mod.audit(
        root, check_baselines=True, kinds=[],
        expected_baselines=expected, baseline_keys=["r3_test_count"])
    assert r_clean["violations"]["baseline_generator_mismatch"] == []
    assert (root / cap_rel).read_text(encoding="utf-8") == orig_txt

    # 手改：把登记值改大（掩盖增长）→ 判红并提示生成命令
    _write(root, cap_rel, "25 tests/unit/a.py\n")
    r_hi = audit_mod.audit(
        root, check_baselines=True, kinds=[],
        expected_baselines=expected, baseline_keys=["r3_test_count"])
    assert r_hi["ok"] is False
    mism = r_hi["violations"]["baseline_generator_mismatch"]
    assert mism and "see1825_ratchet_regenerate.py" in mism[0]["command"]
    assert r_hi["基线与生成器不一致"] == len(mism)

    # 手改：删掉陈旧值、改小，同样判红
    _write(root, cap_rel, "")
    r_zero = audit_mod.audit(
        root, check_baselines=True, kinds=[],
        expected_baselines=expected, baseline_keys=["r3_test_count"])
    assert len(r_zero["violations"]["baseline_generator_mismatch"]) == 1


def test_real_repo_ratchet_baselines_match_generator_readonly(regen_mod, audit_mod):
    # 四条基线与生成器真树计算一致（r3 在沙箱内无法嵌套收集时仅核对其余三条真值）
    for key in ("r1_file_length", "r2_cross_domain", "r4_seam"):
        exp = regen_mod.compute_expected(key, REPO)
        cur = regen_mod.read_current(key, REPO)
        assert cur == exp, f"{key} 基线与生成器计算不一致：差集 {len(set(cur) ^ set(exp))}"


def test_inventory_lists_all_enumerated_with_position_category_reason(audit_mod, tmp_path):
    root = tmp_path / "inv"
    src = ("COUNT_X = 30\n" "COUNT_Y = 31" + _ann("COUNT_Y 对应分组维度的预期个数上限") + "\n")
    _write(root, "tests/test_i.py", src)
    res = audit_mod.audit(root, check_baselines=False)
    assert len(res["inventory"]) == res["pins_enumerated"] == 2
    reg = [i for i in res["inventory"] if i["registered"]]
    unreg = [i for i in res["inventory"] if not i["registered"]]
    assert len(reg) == 1 and reg[0]["category"] == "implementation-behavior"
    assert len(unreg) == 1 and unreg[0]["category"] is None and unreg[0]["reason"] is None
    md = audit_mod.render_inventory_md(res)
    assert "COUNT_Y" in md and "位置" in md and "类别" in md and "理由" in md
