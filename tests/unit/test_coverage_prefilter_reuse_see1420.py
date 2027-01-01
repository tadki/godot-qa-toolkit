from godot_qa_toolkit.attrmap import map_source as ams
"""§SPEC-1420-12：P2 coverage 前置过滤 + `--reuse-coverage`（定案 L3/D7）。

SEE-1594 S2（A04/A05）迁移：/1 手动 store 退役——prefilter 数据源只剩
映射派生链（/2 投影缓存绑定映射内容与执行证据 → live 现场投影）。
covered 位点 verdict 与全量跑一致 + uncovered 全部显式标记（不进 ok 门禁、
不消耗预算）；P3 卡尺（--mutation/--lines）绕过前置过滤——随机抽查被剔
位点防假阴性的通道。
"""

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import json
import sys
from pathlib import Path


import tests.unit.attribution_fixtures as fx
from godot_qa_toolkit import coverlink
from godot_qa_toolkit.coverlink import save_coverage
from godot_qa_toolkit.digest import sha256_file
from godot_qa_toolkit.mutation import runner as mrunner
from godot_qa_toolkit.mutation import truth_select
from godot_qa_toolkit.mutation.identity import identity_pack
from godot_qa_toolkit.gutexec.engine import detect_binary_kind

IDENT = "test_x.gd::t1"  # 运行时注册表裸名形态（选面侧按名查表）
GLOB = "res://tests/"


def _ident(proj):
    """SEE-1550 L1：prefilter 要求 store 身份包全匹配——测试侧用与
    run_mutation 同源的 pack 落盘（同进程同缓存，godot --version 稳定）。"""
    return identity_pack(str(proj), detect_binary_kind())


SRC = ("func add(a, b):\n"
       "\treturn a + b\n"
       "\n"
       "func sub(a, b):\n"
       "\treturn a - b\n")

KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"


def _write_project(tmp_path, src=SRC):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text(src)
    # recipe 可先于任何 run_mutation 构建成功——防止 _fresh_recipe_hash 的
    # lru_cache 把早期 None（recipe 不可构建）缓存住毒化后续种子/绑定。
    fx.install_recipe(proj)
    # 真实测试文件：auto 选面按 tests 树查表解析身份（S2.1 行为钉走选面路径）
    (proj / "tests" / "test_x.gd").write_text("extends GutTest\n")
    ams._fresh_recipe_hash.cache_clear()
    return proj, target


def _seed_projection(proj, target, covered, instrumentable, *, identity=True):
    """B07b 双供面：`run_mutation` 全链同时穿过 selection（truth_select
    属 B08，仍读旧图 → `legacy_compat=True` 供面）与 prefilter（B07b 账本
    → 非 legacy 种账本供面）。同身份同行事实两写幂等（create-if-absent）。"""
    rel = "calc.gd"
    fx.line_facts_map(
        proj, {IDENT: {rel: sorted(covered)}},
        instrumentable={rel: sorted(instrumentable)},
        legacy_compat=True)
    fx.line_facts_map(
        proj, {IDENT: {rel: sorted(covered)}},
        instrumentable={rel: sorted(instrumentable)})


def _current_doc(proj):
    return ams.load_map(str(Path(proj) / ".qa-cache"
                                     / "attribution-map.json"))


class TestProjectionCacheProvenance:
    def test_save_and_load_roundtrip(self, tmp_path):
        """B07b 账本绑定口径：save_coverage 写 /2 条目（账本绑定包）→
        `load_projection_entry` 读回 covered 行集（基础 provenance 通过）。"""
        proj, target = _write_project(tmp_path)
        from godot_qa_toolkit.attrmap import ledger_entry as _le
        binding = {"source": coverlink.PROJECTION_SOURCE_LEDGER,
                   "ledger_fingerprint": _le.ledger_fingerprint(str(proj)),
                   "tests_glob": GLOB,
                   "target_file_sha256": sha256_file(target)}
        assert save_coverage({2, 3, 5}, 6, str(proj), str(target), GLOB,
                             instrumentable_lines={2, 3, 5},
                             identity=_ident(proj),
                             projection=binding) is True
        raw, reason = coverlink.load_projection_entry(
            str(proj), str(target), GLOB, identity=_ident(proj))
        assert reason is None
        assert raw["covered_lines"] == [2, 3, 5]

    def test_source_change_invalidates(self, tmp_path):
        """B07b 账本绑定口径：目标源码变更 → 基础 provenance（source
        sha1）失配 → 显式失效（宁 miss 不假过滤）。"""
        proj, target = _write_project(tmp_path)
        from godot_qa_toolkit.attrmap import ledger_entry as _le
        binding = {"source": coverlink.PROJECTION_SOURCE_LEDGER,
                   "ledger_fingerprint": _le.ledger_fingerprint(str(proj)),
                   "tests_glob": GLOB,
                   "target_file_sha256": sha256_file(target)}
        assert save_coverage({2, 3}, 6, str(proj), str(target), GLOB,
                             instrumentable_lines={2, 3},
                             identity=_ident(proj),
                             projection=binding) is True
        target.write_text(SRC + "\n# touched\n")
        raw, reason = coverlink.load_projection_entry(
            str(proj), str(target), GLOB, identity=_ident(proj))
        assert raw is None
        assert "source changed" in reason

    def test_glob_mismatch_invalidates(self, tmp_path):
        proj, target = _write_project(tmp_path)
        _seed_projection(proj, target, {2}, {2})
        lines, reason = coverlink.load_projected_coverage(
            str(proj), str(target), "res://tests/unit/")
        assert lines is None
        assert "tests_glob" in reason

    def test_missing_cache_degrades_with_reason(self, tmp_path):
        proj, target = _write_project(tmp_path)
        lines, reason = coverlink.load_projected_coverage(
            str(proj), str(target), GLOB)
        assert lines is None
        assert "no projected coverage" in reason


class TestCoveragePrefilter:
    def test_uncovered_sites_marked_and_not_executed(self, tmp_path,
                                                     monkeypatch):
        proj, target = _write_project(tmp_path)
        # 行 2（add 体）覆盖；行 5（sub 体）未覆盖；位点行全部可插桩（D3）
        _seed_projection(proj, target, {2}, {2, 5})
        calls = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(mrunner, "_run_gut_on_project", fake)
        # S2.1：显式 --tests 不再消费 map 派生 prefilter——行为钉走
        # selection 真实解析路径（行级选面 + 新鲜映射）
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 select_mode="line", reuse_coverage=True)
        uncovered = [f for f in r["failures"] if f["verdict"] == "uncovered"]
        assert len(uncovered) == 3  # sub 的 3 个位点全部显式标记
        assert all(f["line"] == 5 for f in uncovered)
        # covered 位点照常执行
        pf = r["summary"]["coverage_prefilter"]
        assert pf["uncovered"] == 3 and pf["covered_executed"] == 3
        assert pf["source"] in ("projection_live", "projection_store")
        assert r["summary"]["killed"] == 3

    def test_uncovered_not_in_ok_gate(self, tmp_path, monkeypatch):
        """uncovered 不计入 ok 门禁失败档——quality 信号非工具失败。"""
        proj, target = _write_project(tmp_path)
        _seed_projection(proj, target, {2}, {2, 5})

        state = {"n": 0}

        def kill_all(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(mrunner, "_run_gut_on_project", kill_all)
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 select_mode="line", reuse_coverage=True)
        assert r["ok"] is True  # covered 全 killed + uncovered 显式跳过

    def test_store_miss_runs_unfiltered_with_disclosure(self, tmp_path,
                                                        monkeypatch,
                                                        capsys):
        """S2.1 语义双钉：显式 --tests（无 selection 映射）→ map 派生层
        跳过并披露；无默认 map 时同理——两种 miss 形态都不过滤。"""
        proj, target = _write_project(tmp_path)

        state = {"n": 0}

        def kill_all(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(mrunner, "_run_gut_on_project", kill_all)
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 tests_glob=GLOB,
                                 reuse_coverage=True)
        assert r["summary"]["coverage_prefilter"] == "store_miss"
        err = capsys.readouterr().err
        assert "coverage store miss" in err
        assert r["summary"]["killed"] == 6  # 未过滤

    def test_prefilter_before_budget(self, tmp_path, monkeypatch):
        """预算只花在 covered 位点上——uncovered 不消耗预算（前置语义）。"""
        src = ("func one(a):\n"
               "\treturn a + 1\n"
               "\n"
               "func two(a):\n"
               "\treturn a + 2\n")
        proj, target = _write_project(tmp_path, src)
        # 只覆盖 two 体（行 5）；one（行 2）uncovered；位点行全可插桩（D3）
        _seed_projection(proj, target, {5}, {2, 5})
        calls = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        monkeypatch.setattr(mrunner, "_run_gut_on_project", fake)
        r = runner_batch.run_mutation(str(target), str(proj), budget=2,
                                 select_mode="line", reuse_coverage=True)
        s = r["summary"]
        # one 的 5 位点 uncovered 显式标记；two 的 3 位点 covered，budget=2 截断
        pf = s["coverage_prefilter"]
        assert pf["uncovered"] == 5 and pf["covered_executed"] == 2
        assert s["executed"] == 2
        uncovered = [f for f in r["failures"] if f["verdict"] == "uncovered"]
        assert len(uncovered) == 5


class TestCoveredVerdictConsistency:
    def test_covered_verdicts_match_full_run(self, tmp_path, monkeypatch):
        """§12 验收口径：covered 位点 verdict 集合与全量跑完全一致。"""
        proj, target = _write_project(tmp_path)

        def mk_kill_all():
            state = {"n": 0}

            def kill_all(root, timeout_s=60, tests_glob=None):
                state["n"] += 1
                if state["n"] == 1:
                    return (0, "baseline ok")
                return (1, KILL_TAIL)

            return kill_all

        monkeypatch.setattr(mrunner, "_run_gut_on_project", mk_kill_all())
        # 只覆盖 add 体（行 2）→ covered 位点 = 3；位点行全可插桩（D3）。
        # 种子先行：auto 选面（mode=auto）在两腿都需要新鲜映射；
        # 全量对照腿显式关断 prefilter（reuse_coverage=False）。
        _seed_projection(proj, target, {2}, {2, 5})
        full = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                    select_mode="line", mutate_all=True,
                                    reuse_coverage=False)
        # SEE-1756 R3-M6 改钉：四条入口的覆盖段同一判定——行级选面下，
        # 可插桩但无映射测试的行（行 5）在全量腿同样 uncovered 跳过；
        # covered 位点（行 2 × 3）两腿 verdict 集合逐位一致。
        assert full["summary"]["killed"] == 3
        monkeypatch.setattr(mrunner, "_run_gut_on_project", mk_kill_all())
        filtered = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                        select_mode="line", mutate_all=True,
                                        reuse_coverage=True)
        # covered 位点（3 个）与全量跑同口径 killed；uncovered 3 显式标记
        assert filtered["summary"]["killed"] == 3
        assert filtered["summary"]["coverage_prefilter"]["uncovered"] == 3
        assert filtered["ok"] is True and full["ok"] is True


class TestExplicitTestsNoMapPrefilter:
    """SEE-1594 S2.1 MEDIUM-1：显式 `--tests`（selection 运行但无 mapping）
    → map 派生 prefilter 显式跳过并披露——不重猜默认 map（旧实现回退默认
    map 过滤 = 隐性第二真源，本反例 RED）。"""

    def test_explicit_tests_does_not_read_default_map(self, tmp_path,
                                                      monkeypatch, capsys):
        proj, target = _write_project(tmp_path)
        # 默认位置的映射 + /2 条目：行 2 covered、行 5 uncovered——若实现
        # 回退默认 map，sub 的 3 位点会被过滤（killed=3）
        _seed_projection(proj, target, {2}, {2, 5})
        state = {"n": 0}

        def kill_all(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(mrunner, "_run_gut_on_project", kill_all)
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 tests_glob=GLOB,
                                 reuse_coverage=True)
        s = r["summary"]
        pf = s["coverage_prefilter"]
        assert isinstance(pf, str), (
            f"explicit --tests must skip map-derived prefilter, got {pf!r}")
        assert pf == "store_miss"
        # 未过滤：全部 6 位点真实执行（默认 map 的行事实未参与）
        assert s["killed"] == 6
        err = capsys.readouterr().err
        assert "coverage store miss" in err
        assert "selection resolved no attribution map" in err


class TestCaliperBypassesPrefilter:
    def test_selection_reruns_uncovered_site(self, tmp_path, monkeypatch):
        """P3 卡尺随机抽查被剔位点防假阴性：显式寻址绕过 coverage 前置。"""
        proj, target = _write_project(tmp_path)
        _seed_projection(proj, target, {2}, {2, 5})
        sid = f"{target}#func:sub#1"
        calls = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(mrunner, "_run_gut_on_project", fake)
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 tests_glob=GLOB,
                                 select_ids=[sid], reuse_coverage=True)
        # uncovered 位点仍被强制执行（1 baseline + 1 mutant）
        assert calls["n"] == 2
        assert r["summary"]["executed"] == 1
        assert r["ok"] is True
