"""SEE-1807 §SPEC-008：选测不设数量/比例阈值、不截断（>500 脚本仍全返）。

独立目标（与 §SPEC-007 零共目标）；验证超 hub 默认 20 扇出也不漏选、声明轨
与记录轨同规模无截断。公开 API 驱动，零引擎、零私有引用。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit import gdself
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls

from tests.support import ledger_seed as seed


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def test_over_500_static_consumers_exact_all_returned(tmp_path):
    files = {"prod.gd": seed.node_src()}
    expected = set()
    for i in range(520):
        rel = f"tests/unit/test_bulk_{i:03d}.gd"
        files[rel] = seed.gut_src(["test_a"], preloads=["prod.gd"])
        expected.add("res://" + rel)
    proj = seed.make_project(tmp_path, files=files, features=())
    root = str(proj)
    out = le.select_tests(root, ["prod.gd"])
    assert len(out["scripts"]) == 520  # pin: implementation-behavior: scripts 选测输出列表完整返回不截断共 520 项
    assert set(out["scripts"]) == expected
    assert out["scripts"] == sorted(expected)


def test_over_500_declared_deps_all_selected_without_cap(tmp_path):
    n = 550
    files = {"data.txt": "seed\n"}
    expected = set()
    for i in range(n):
        rel = f"tests/unit/test_decl_{i:03d}.gd"
        files[rel] = seed.gut_src(["test_a"])
        expected.add("res://" + rel)
    proj = seed.make_project(tmp_path, files=files, features=())
    root = str(proj)
    ls.save_decl_deps(root, {s: ["data.txt"] for s in sorted(expected)})
    out = le.select_tests(root, ["data.txt"], include_static=False)
    assert len(out["scripts"]) == n
    assert set(out["scripts"]) == expected
    assert all(out["sources"][s] == ["declared"] for s in out["scripts"])


def test_fanout_over_default_20_helper_consumers_not_hub_truncated(tmp_path):
    files = {"tests/unit/hub_helper_mod.gd": seed.node_src()}
    expected = set()
    for i in range(60):
        rel = f"tests/unit/test_fan_{i:02d}.gd"
        files[rel] = seed.gut_src(["test_a"], preloads=["tests/unit/hub_helper_mod.gd"])
        expected.add("res://" + rel)
    proj = seed.make_project(tmp_path, files=files, features=())
    root = str(proj)
    seed.seed_ledger(proj, [])
    out = le.select_tests(root, ["tests/unit/hub_helper_mod.gd"],
                          include_declared=False)
    assert len(out["scripts"]) == 60  # pin: implementation-behavior: 扇出超过默认 20 时选测输出 scripts 完整 60 项
    assert set(out["scripts"]) == expected


def test_record_track_over_50_records_untruncated_expired(tmp_path):
    files = {"prod.gd": seed.node_src()}
    for i in range(60):
        files[f"tests/unit/test_rec_{i:02d}.gd"] = seed.gut_src(["test_a"])
    proj = seed.make_project(tmp_path, files=files, features=())
    root = str(proj)
    idx = gdself.build_index(root)
    sha_cache: dict = {}
    recs = []
    for i in range(60):
        sres = f"res://tests/unit/test_rec_{i:02d}.gd"
        recs.append(seed.make_rec(root, f"{sres}::test_a", sres,
                                  {"prod.gd": [2]}, index=idx,
                                  sha_cache=sha_cache))
    seed.seed_ledger(proj, recs, index=idx)
    (proj / "prod.gd").write_text(seed.node_src() + "# dirty\n", encoding="utf-8")
    out = le.select_tests(root, ["prod.gd"], include_static=False,
                          include_declared=False)
    assert len(out["scripts"]) == 60  # pin: implementation-behavior: 超过 50 条记录轨道选测脚本列表保留 60 项不截
    assert len(out["expired_unfilled"]) == 60  # pin: implementation-behavior: 过期未填轨道 expired_unfilled 列表同样保留 60 项
    for ident in out["expired_unfilled"]:
        assert ident.partition("::")[0] in out["scripts"]


def test_no_ratio_threshold_or_partial_subset_at_scale(tmp_path):
    # 40 个 GUT 测试中只有 5 个覆盖/引用 prod.gd：既不因比例小而漏选，
    # 也不因旧全量比例阈值被放大成全部 40 个
    files = {"prod.gd": seed.node_src()}
    hit = set()
    for i in range(40):
        rel = f"tests/unit/test_ratio_{i:02d}.gd"
        pre = ["prod.gd"] if i < 5 else []
        files[rel] = seed.gut_src(["test_a"], preloads=pre)
        if i < 5:
            hit.add("res://" + rel)
    proj = seed.make_project(tmp_path, files=files, features=())
    root = str(proj)
    seed.seed_ledger(proj, [])
    out = le.select_tests(root, ["prod.gd"])
    assert set(out["scripts"]) == hit
    assert set(out["sources"]) == set(out["scripts"])
    assert all(out["sources"][s] for s in out["scripts"])
    assert Path(root, "prod.gd").is_file() and lsel.compute_instrument_targets(
        root, ["prod.gd"]) == ["prod.gd"]
