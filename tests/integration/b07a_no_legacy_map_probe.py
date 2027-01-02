"""SEE-1840 B07a 零旧图拦截自证探针（非 pytest 用例；§SPEC-021 全量拦截
归 B09 接线，本脚本只对本批 4 个消费方做进程内拦截自证 + 负控抓红）。

拦截范围：
- 文件 IO：`builtins.open`/`io.open`/`os.open` 与 `os.replace`/`os.rename`/
  `os.link`，basename 为 `attribution-map.json`、或以 `attribution-map.json.`
  开头（含 `.lock`）、或以 `.attribution-map.json.` 开头均拦（replace/rename/
  link 同查 src/dst）；
- 旧层函数桩：`map_source.load_map`/`_load_map_doc`/`read_map_doc_soft` 与
  `ledger_projection.export_legacy_map`/`project_legacy_doc`/`project_tables`
  替换为调用即抛 `LegacyMapIOBlockedError`（继承 AssertionError）。

代表入口：`coverage/mapping.project_file_coverage`、
`coverage/runner.run_coverage`、`cli_measure_risk.cmd_measure_risk`
（mode=off、账本预建——与 conftest 测试面同环境）、
`risk/map_measure.map_scan_measure` 两车道。负控：拦截开启下直调旧层
函数与直写旧图路径必须抓红；无拦截对照证明拦截真实生效。

运行：`PYTHONPATH="$PWD/src" python3 tests/integration/b07a_no_legacy_map_probe.py`
"""

from __future__ import annotations

import builtins
import contextlib
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


class LegacyMapIOBlockedError(AssertionError):
    """旧图 IO/旧层调用在拦截开启时一律具名抓红。"""


def _is_legacy_map_name(name: str) -> bool:
    base = os.path.basename(str(name))
    return (base == "attribution-map.json"
            or base.startswith("attribution-map.json.")
            or base.startswith(".attribution-map.json."))


class _Guard:
    def __init__(self) -> None:
        self._real = {}

    def install(self) -> None:
        real_open = builtins.open
        real_io_open = io.open
        real_os_open = os.open

        def guarded_open(file, *a, **k):
            if _is_legacy_map_name(file):
                raise LegacyMapIOBlockedError(
                    f"legacy attribution-map IO blocked: open({file!r})")
            return real_open(file, *a, **k)

        def guarded_io_open(file, *a, **k):
            if _is_legacy_map_name(file):
                raise LegacyMapIOBlockedError(
                    f"legacy attribution-map IO blocked: io.open({file!r})")
            return real_io_open(file, *a, **k)

        def guarded_os_open(path, *a, **k):
            if _is_legacy_map_name(path):
                raise LegacyMapIOBlockedError(
                    f"legacy attribution-map IO blocked: os.open({path!r})")
            return real_os_open(path, *a, **k)

        def _pair_blocked(src, dst) -> bool:
            return _is_legacy_map_name(src) or _is_legacy_map_name(dst)

        real_replace, real_rename, real_link = (
            os.replace, os.rename, os.link)

        def guarded_replace(src, dst, *a, **k):
            if _pair_blocked(src, dst):
                raise LegacyMapIOBlockedError(
                    f"legacy attribution-map IO blocked: os.replace({src!r}, {dst!r})")
            return real_replace(src, dst, *a, **k)

        def guarded_rename(src, dst, *a, **k):
            if _pair_blocked(src, dst):
                raise LegacyMapIOBlockedError(
                    f"legacy attribution-map IO blocked: os.rename({src!r}, {dst!r})")
            return real_rename(src, dst, *a, **k)

        def guarded_link(src, dst, *a, **k):
            if _pair_blocked(src, dst):
                raise LegacyMapIOBlockedError(
                    f"legacy attribution-map IO blocked: os.link({src!r}, {dst!r})")
            return real_link(src, dst, *a, **k)

        self._real = {
            "open": real_open, "io.open": real_io_open,
            "os.open": real_os_open, "os.replace": real_replace,
            "os.rename": real_rename, "os.link": real_link,
        }
        builtins.open = guarded_open
        io.open = guarded_io_open
        os.open = guarded_os_open
        os.replace = guarded_replace
        os.rename = guarded_rename
        os.link = guarded_link

        for mod_name, syms in (
                ("godot_qa_toolkit.attrmap.map_source",
                 ("load_map", "_load_map_doc", "read_map_doc_soft")),
                ("godot_qa_toolkit.attrmap.ledger_projection",
                 ("export_legacy_map", "project_legacy_doc",
                  "project_tables"))):
            mod = importlib.import_module(mod_name)
            for sym in syms:
                orig = getattr(mod, sym, None)
                if orig is not None:
                    self._real[f"{mod_name}.{sym}"] = orig
                    setattr(mod, sym, _blocked_stub(mod_name, sym))

    def uninstall(self) -> None:
        builtins.open = self._real["open"]
        io.open = self._real["io.open"]
        os.open = self._real["os.open"]
        os.replace = self._real["os.replace"]
        os.rename = self._real["os.rename"]
        os.link = self._real["os.link"]
        for key, orig in list(self._real.items()):
            if "." in key:
                mod_name, sym = key.rsplit(".", 1)
                mod = importlib.import_module(mod_name)
                setattr(mod, sym, orig)


def _blocked_stub(mod_name: str, sym: str):
    def _blocked(*_a, **_k):
        raise LegacyMapIOBlockedError(
            f"legacy map layer call blocked: {mod_name}.{sym}")
    return _blocked


def _build_project(root: Path) -> None:
    (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    (root / "systems").mkdir(parents=True)
    (root / "systems" / "calc.gd").write_text(
        "extends RefCounted\nfunc work(n: int) -> int:\n\tvar acc = 0\n"
        "\tfor i in range(n):\n\t\tacc += i\n\treturn acc\n", encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_work() -> void:\n\tpass\n",
        encoding="utf-8")
    (root / "tests" / "test_x.gd").write_text("extends Node\n",
                                              encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/"], "include_subdirs": True,
        "prefix": "test_"}), encoding="utf-8")


def _seed(root: Path) -> None:
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REPO / "src"))
    from tests.unit import attribution_fixtures as fx

    fx.write_map(root, {
        "systems/calc.gd": ["res://tests/unit/test_a.gd::test_work"],
        "tests/test_x.gd": [],
    })


class _FakeWarmRunner:
    """公开方法契约的假 GUT 执行原语（供预热原生续新夹具免引擎跑续新写回）。"""

    def __init__(self, lines):
        self.lines = lines

    def _payload(self, scripts_res):
        t2l, verdicts = {}, {}
        for s in scripts_res:
            ident = f"{s}::test_a"
            t2l[ident] = {k: list(v) for k, v in self.lines.items()}
            verdicts[ident] = {"verdict": "green", "classification": None}
        return {
            "probe_measured": False, "test_to_lines": t2l,
            "script_to_lines": {}, "test_to_functions": {},
            "script_to_functions": {}, "verdicts": verdicts,
            "ran_idents": list(verdicts), "executed_scripts": list(scripts_res),
            "not_run": [], "timed_out": [],
        }

    def measure_gut_instrumented(self, project_root, instrument_rels, script_names,
                                 timeout_s, **kw):
        from godot_qa_toolkit import toolchain_face
        all_res = toolchain_face.gut_test_scripts(project_root)
        wanted = {Path(s).name for s in script_names}
        scripts_res = sorted({r for r in all_res if Path(r).name in wanted})
        p = self._payload(scripts_res)
        p["probe_measured"] = True
        p["leg_evidence"] = {"bundles": 1, "probes_fired": 3, "vacuous": False}
        p["csv_log_paths"] = []
        p["csv_completed_scripts"] = []
        p["csv_missing_paths"] = []
        p["parallelism"] = 1
        return p

    def measure_gut_uninstrumented(self, project_root, script_rels, timeout_s, **kw):
        scripts_res = [s if s.startswith("res://") else "res://" + s for s in script_rels]
        out = self._payload(scripts_res)
        out["csv_log_paths"] = []
        out["csv_completed_scripts"] = []
        out["csv_missing_paths"] = []
        out["parallelism"] = 1
        return out

    def measure_gherkin(self, project_root, feature_keys, instrument_rels, timeout_s, **kw):
        return {"test_to_lines": {}, "test_to_functions": {}, "verdicts": {},
                "feature_keys": list(feature_keys), "not_run": [], "timed_out": []}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="b07a_probe_"))
    root = tmp / "proj"
    root.mkdir()
    _build_project(root)
    _seed(root)
    # run_exit 用例的 --test-attribution 导出产物在拦截安装前写好
    # （拦截开启后该路径的写会被抓红——产物写属于旧图写边界）。
    amap = root / ".qa-cache" / "attribution-map.json"
    amap.parent.mkdir(parents=True, exist_ok=True)
    amap.write_text("{}", encoding="utf-8")
    _pre_probe_amap = amap
    env = dict(os.environ)
    env["GQT_ATTRIBUTION_MAP_MODE"] = "off"
    os.environ.update(env)

    from godot_qa_toolkit.coverage.mapping import project_file_coverage
    from godot_qa_toolkit.coverage.runner import run_coverage
    from godot_qa_toolkit.risk.map_measure import map_scan_measure
    from godot_qa_toolkit.mutation.prefilter import resolve_coverage_for_prefilter
    from godot_qa_toolkit.mutation.testscan import explicit_face_warning
    from godot_qa_toolkit.measurement.run_exit import attribution_usable

    guard = _Guard()
    guard.install()
    try:
        # 1) coverage/mapping 代表入口
        r = project_file_coverage(str(root), str(root / "systems" / "calc.gd"))
        assert r["coverage_percent"] == 50.0, r
        assert r["map_path"].endswith(".qa-cache/ledger-v1")
        print("PROBE mapping OK:", sorted(r["covered_lines"]))
        # 2) coverage/runner 代表入口
        out = run_coverage(str(root / "systems" / "calc.gd"), str(root),
                           min_percent=40.0)
        assert out["ok"] is True, out
        assert out["summary"]["probes_fired"] == 640
        print("PROBE runner OK:", out["summary"]["hits_lines"])
        # 3) risk/map_measure 代表入口（两车道）
        m = map_scan_measure(str(root))
        core = m("systems/calc.gd", "src", "res://tests/unit/", lane="core")
        score = m("systems/calc.gd", "src", None, lane="score")
        assert core["ok"] is True and score["ok"] is True, (core, score)
        assert score["summary"]["coverage_caliber"] == "two_arm_union"
        print("PROBE map_measure OK:",
              core["summary"]["hits_lines"], score["summary"]["hits_lines"])
        # 4) cli_measure_risk 代表入口（mode=off + 账本预建，cmd 层全链）
        from godot_qa_toolkit import cli_measure_risk
        print("PROBE cli_measure_risk cmd entry:")
        args_ns = type("NS", (), {})()
        args_ns.files = [str(root / "systems" / "calc.gd")]
        args_ns.project_root = str(root)
        args_ns.skip_measure = False
        args_ns.core_tests = "res://tests/unit/"
        args_ns.full_tests = None
        args_ns.report = str(tmp / "risk-report.json")
        args_ns.performance_file = None
        args_ns.godot_bin = None
        rc = cli_measure_risk.cmd_measure_risk(args_ns)
        assert rc == 0, rc
        report_doc = json.loads(
            Path(args_ns.report).read_text(encoding="utf-8"))
        assert report_doc["coverage_diagnostic"], report_doc
        print("PROBE cli_measure_risk cmd OK: rc=0,",
              "diagnostic entries =", len(report_doc["coverage_diagnostic"]))
        # 5) mutation/prefilter 代表入口（账本行事实 live 投影 + 缓存绑定）
        pf_cov, pf_inst, pf_reason, pf_source = resolve_coverage_for_prefilter(
            str(root), str(root / "systems" / "calc.gd"),
            "res://tests/unit/",
            scripts=["res://tests/unit/test_a.gd"])
        assert pf_source in ("projection_live", "projection_store"), (
            pf_source, pf_reason)
        assert 2 in pf_cov, (pf_cov, pf_reason)
        print("PROBE prefilter OK:", pf_source, sorted(pf_cov))
        # 6) mutation/testscan 代表入口（归因脚本集账本口径）
        warn = explicit_face_warning(
            str(root), "res://systems/calc.gd", "res://tests/unit/")
        assert warn is None or isinstance(warn, dict), warn
        print("PROBE testscan OK:", warn)
        # 7) measurement/run_exit 代表入口（账本新鲜 + 臂有效 + 时间锚；
        # --test-attribution 导出文件在拦截开启下不可写——改用预置文件绕过
        # 写路径，只验账本判定面）
        import time as _time
        amap = _pre_probe_amap  # 拦截安装前已写好（见 guard.install 前）
        assert attribution_usable(str(amap), _time.monotonic() - 5.0,
                                  str(root)) is True
        print("PROBE run_exit OK: attribution_usable True")
        # 8) mutation/truth_select 文件级/行级/函数级选面（B08-1；账本行
        # 事实，零旧图）
        from types import SimpleNamespace as _NS
        from godot_qa_toolkit.mutation import truth_select as _ts
        sel = _ts.resolve_selection(str(root),
                                    str(root / "systems" / "calc.gd"))
        assert sel["source"] == "runtime_mapping", sel
        assert sel["tests"] == ["res://tests/unit/test_a.gd"], sel
        assert sel["mapping"]["path"].endswith(".qa-cache/ledger-v1"), sel
        print("PROBE truth_select file OK:", sel["source"], sel["tests"])
        lsel = _ts.resolve_line_group_selection(
            str(root), str(root / "systems" / "calc.gd"), [2, 3],
            file_selection=sel)
        assert lsel["source"] == "line_mapping", lsel
        print("PROBE truth_select line OK:", sorted(lsel["tests"]))
        fsel = _ts.resolve_function_selection(
            str(root), str(root / "systems" / "calc.gd"), "calc.gd::work",
            file_selection=sel)
        assert fsel["source"] in ("function_mapping", "file_fallback"), fsel
        print("PROBE truth_select fn OK:", fsel["source"],
              sorted(fsel["tests"]))
        # 9) mutation/truth_lines ownership_for（kill 证书归属，账本身份）
        owner = _ts.ownership_for(str(root), str(root / "systems" / "calc.gd"))
        assert owner is not None and owner.source == "runtime_mapping", owner
        assert owner.owner_of("test_work") == "res://tests/unit/test_a.gd"
        print("PROBE truth_lines ownership OK: runtime_mapping")
        # 10) mutation/planner.site_granularity（行组粒度，账本覆盖包）
        from godot_qa_toolkit.mutation.planner import site_granularity
        selection_meta = {"source": "runtime_mapping",
                          "mapping": sel["mapping"],
                          "tests": sel["tests"],
                          "tests_glob": sel["tests_glob"]}
        mutant = _NS(line=2, stable_id="m1")
        prod_src = (root / "systems" / "calc.gd").read_text(encoding="utf-8")
        faces, selections, mapped, inst = site_granularity(
            str(root), str(root / "systems" / "calc.gd"), prod_src,
            [mutant], selection_meta, "line")
        assert mapped and inst, (faces, selections, mapped, inst)
        print("PROBE planner site_granularity OK:", mapped, sorted(inst))
        # 11) mutation/planning 行组 chunk 切分（账本行事实，组签名分组）
        from godot_qa_toolkit.mutation import planning as _planning
        chunks, group_meta, uncovered = _planning.line_group_chunks(
            str(root / "systems" / "calc.gd"), str(root), "res://tests/unit/",
            None, [mutant], selection_meta, baseline=None,
            timeout_factor=1.0, timeout_s=60, budget=1, mutate_all=False,
            attention=None, run_id="probe", identity=None,
            worker_channel=None, total_sites=1, src=prod_src)
        assert chunks, (chunks, group_meta, uncovered)
        print("PROBE planning line_group_chunks OK:",
              len(chunks), "chunk(s)")
        # ───────────────── B08-2 新增代表入口（全在拦截开启下运行） ─────────────────
        import contextlib as _ctx
        from types import SimpleNamespace as _NSB
        from godot_qa_toolkit import toolchain_face as _tf
        from godot_qa_toolkit.coverlink import MAP_PATH_METADATA_INCONSISTENT as _INCONS
        from godot_qa_toolkit.attrmap import ledger_entry as _le
        from godot_qa_toolkit.attrmap import ledger_cycle as _lcyc
        from godot_qa_toolkit.attrmap import map_disclosure as _md
        from godot_qa_toolkit.attrmap import verdict_source as _vs
        from godot_qa_toolkit.attrmap import ledger_store as _ls
        from godot_qa_toolkit.mutation import equivalent as _eq
        from godot_qa_toolkit.mutation import runner_dryrun as _rd
        from godot_qa_toolkit.mutation import plancheck as _pc
        from godot_qa_toolkit.mutation import runner as _runner_mod
        from godot_qa_toolkit.mutation import runner_batch as _rb
        from tests.support import ledger_seed as _seed_h

        # 12) equivalent 判定表构造（公开 query_file；含零归属行绿测不误判 missing、红测判 red）
        old_env_sub = _tf.env_subkeys
        _tf.env_subkeys = _seed_h.fake_env_subkeys
        try:
            eq_proj = _seed_h.make_project(tmp, "eq_b082", files={
                "prod.gd": _seed_h.node_src(),
                "tests/unit/test_a.gd": _seed_h.gut_src(["test_green0", "test_redg"]),
            }, features=())
            eq_recs = [
                _seed_h.make_rec(str(eq_proj), "res://tests/unit/test_a.gd::test_green0",
                                 "res://tests/unit/test_a.gd", {}),
                _seed_h.make_rec(str(eq_proj), "res://tests/unit/test_a.gd::test_redg",
                                 "res://tests/unit/test_a.gd", {"prod.gd": [2]},
                                 verdict="red"),
            ]
            _seed_h.seed_ledger(eq_proj, eq_recs)
            os.environ["GQT_MUTATION_BASELINE_SOURCE"] = "map"

            def _eq_entry(guard_id):
                return {
                    "match": {"file": "calc.gd", "scope_id": "func:add", "scope_hash": "H1",
                              "line": 2, "column": 11, "kind": "AOR", "operator": "+",
                              "original": "+", "mutated": "-"},
                    "category": "data_convention", "reason": "p", "premise": "p",
                    "guard_tests": [guard_id], "registered_by": "probe",
                    "date": "2027-01-02", "review_status": "accepted",
                }

            site = _NSB(line=2, column=11, kind="AOR", operator="+", original="+",
                        mutated="-", scope_id="func:add", scope_hash="H1", stable_id="s1")
            rg = _eq.query_file(
                str(eq_proj), "func add(a, b):\n\treturn a + b\n", [site],
                file_label="calc.gd",
                project_entries=[_eq_entry("tests/unit/test_a.gd::test_green0")],
                scopes={"func:add": "H1"})
            assert rg.matches and not rg.ineffective, (rg.matches, rg.ineffective)
            rr = _eq.query_file(
                str(eq_proj), "func add(a, b):\n\treturn a + b\n", [site],
                file_label="calc.gd",
                project_entries=[_eq_entry("res://tests/unit/test_a.gd::test_redg")],
                scopes={"func:add": "H1"})
            assert rr.ineffective and rr.ineffective[0]["why"] == "guard_test_red", rr.ineffective
            print("PROBE B08-2 equivalent verdict table OK: green_noattr_effective, red_guard_red")
        finally:
            _tf.env_subkeys = old_env_sub

        # 13) map 源基线快照合成与薄委托壳（ledger_entry 公开接口与 verdict_source 薄委托逐字节一致）
        from godot_qa_toolkit.gutexec.parse import parse_failures_with_scripts as _parse_fws
        syn_le, fail_le = _le.verdict_baseline_snapshots([], str(root), "tests/unit")
        syn_vs, fail_vs = _vs.map_baseline_snapshots([], str(root), "tests/unit")
        assert fail_le == fail_vs == {} and syn_le == syn_vs, (syn_le, syn_vs)
        snap_u = syn_le["tests/unit"]
        assert snap_u["source"] == "map" and set(snap_u) == {
            "rc", "tail", "elapsed", "source", "red_names", "red_pairs"}
        assert isinstance(snap_u["red_pairs"], list)
        assert isinstance(_parse_fws(snap_u["tail"]), set)
        print("PROBE B08-2 baseline snapshot synthesis & thin shell OK:",
              "rc=", snap_u["rc"], "red_pairs=", len(snap_u["red_pairs"]))

        # 14) runner_plan map_path 派生（含无 path 走哨兵常量对象同值）
        real_pe = _runner_mod.plan_execution
        try:
            seen_mp = []
            def _spy_pe(*a, **kw):
                seen_mp.append(kw.get("map_path"))
                return ({}, [], [], {}, [], [])
            _runner_mod.plan_execution = _spy_pe
            _rb.run_mutation(
                str(root / "systems" / "calc.gd"), str(root), budget=10, timeout_s=30,
                tests_glob="res://tests/unit/", select_mode="line",
                selection_meta={"source": "runtime_mapping", "mapping": {},
                                "tests": ["res://tests/unit/test_a.gd"],
                                "tests_glob": "res://tests/unit/", "zero_ref": False})
            assert seen_mp and all(mp is _INCONS for mp in seen_mp), seen_mp
            seen_mp.clear()
            _rb.run_mutation(
                str(root / "systems" / "calc.gd"), str(root), budget=10, timeout_s=30,
                tests_glob="res://tests/unit/", select_mode="line",
                selection_meta={"source": "runtime_mapping",
                                "mapping": {"path": str(root / ".qa-cache" / "ledger-v1")},
                                "tests": ["res://tests/unit/test_a.gd"],
                                "tests_glob": "res://tests/unit/", "zero_ref": False})
            assert seen_mp and all(
                mp == str(root / ".qa-cache" / "ledger-v1") for mp in seen_mp), seen_mp
        finally:
            _runner_mod.plan_execution = real_pe
        print("PROBE B08-2 runner_plan map_path derivation OK: sentinel_and_path_passthrough")

        # 15) runner_dryrun 预览 map 状态与 map_bytes（账本信息量，非 stat 假值）
        pv = _rd.dry_run_map_preview(str(root))
        assert pv == {"present": True, "fresh": True, "reason": "map_fresh"}, pv
        old_map_mode = os.environ.get("GQT_ATTRIBUTION_MAP_MODE")
        os.environ["GQT_ATTRIBUTION_MAP_MODE"] = "auto"
        buf = io.StringIO()
        try:
            from godot_qa_toolkit import cli as _cli
            with _ctx.redirect_stdout(buf):
                rc_dry = _cli.main(["mutation", str(root / "systems" / "calc.gd"),
                                    "--project-root", str(root), "--dry-run"])
        finally:
            if old_map_mode is None:
                os.environ.pop("GQT_ATTRIBUTION_MAP_MODE", None)
            else:
                os.environ["GQT_ATTRIBUTION_MAP_MODE"] = old_map_mode
        assert rc_dry == 0, rc_dry
        summary_dry = json.loads(buf.getvalue())["summary"]
        mb = summary_dry["selection_scale"]["map_bytes"]
        assert isinstance(mb, int) and mb > 0, summary_dry.get("selection_scale")
        print("PROBE B08-2 runner_dryrun preview & map_bytes OK:",
              pv["reason"], "map_bytes=", mb)

        # 16) plancheck map 段（fresh 零告警；无账本 source 为 .qa-cache/ledger-v1 (ledger)）
        old_gbin = os.environ.get("GQT_GODOT_BIN")
        os.environ["GQT_GODOT_BIN"] = "/bin/sh"
        try:
            plan_fresh = _pc.static_plan(str(root), str(root / "systems" / "calc.gd"))
            w_fresh = [p for p in plan_fresh["problems"]
                       if p["code"] == "attribution_map_missing_or_stale"]
            assert w_fresh == [], w_fresh
            miss_proj = _seed_h.make_project(tmp, "pl_miss_b082", files={
                "prod.gd": _seed_h.node_src(),
                "tests/unit/test_a.gd": _seed_h.gut_src(["test_a"]),
            }, features=())
            plan_miss = _pc.static_plan(str(miss_proj), str(miss_proj / "prod.gd"))
            w_miss = [p for p in plan_miss["problems"]
                      if p["code"] == "attribution_map_missing_or_stale"]
            assert len(w_miss) == 1, w_miss
            assert w_miss[0]["source"] == ".qa-cache/ledger-v1 (ledger)", w_miss[0]
            assert w_miss[0]["evidence"]["present"] is False
        finally:
            if old_gbin is None:
                os.environ.pop("GQT_GODOT_BIN", None)
            else:
                os.environ["GQT_GODOT_BIN"] = old_gbin
        print("PROBE B08-2 plancheck map section OK: fresh_clean, missing_source_ledger_v1")

        # 17) map_disclosure.warm_map_if_enabled（fresh 短路 + stale 非硬链目录原生续新零旧图）
        old_mode2 = os.environ.get("GQT_ATTRIBUTION_MAP_MODE")
        old_env_sub2 = _tf.env_subkeys
        real_rl = _le.refresh_ledger
        try:
            os.environ["GQT_ATTRIBUTION_MAP_MODE"] = "auto"
            _tf.env_subkeys = _seed_h.fake_env_subkeys
            w_proj = _seed_h.make_project(tmp, "warm_stale_b082", files={
                "prod.gd": _seed_h.node_src(),
                "tests/unit/test_a.gd": _seed_h.gut_src(["test_a"]),
            }, features=())
            w_root = str(w_proj)
            _seed_h.seed_ledger(w_proj, [
                _seed_h.make_rec(w_root, "res://tests/unit/test_a.gd::test_a",
                                 "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
            ])
            # /tmp 非硬链复制件：再复制到独立新目录改内容造 stale，绝不就地改种子
            w_copy_root = str(tmp / "warm_stale_copy")
            shutil.copytree(w_root, w_copy_root, copy_function=shutil.copy2)
            (Path(w_copy_root) / "prod.gd").write_text(
                _seed_h.node_src() + "# stale drift on copy\n", encoding="utf-8")
            fake_runner = _FakeWarmRunner(lines={"prod.gd": [2]})

            def _wrap_rl(project_root, files=None, timeout_s=None, renew_budget_s=None, **kw):
                return _lcyc.refresh_cycle(
                    project_root, files, timeout_s, renew_budget_s=renew_budget_s,
                    runner=fake_runner, **kw)

            _le.refresh_ledger = _wrap_rl
            sink_stale = []
            _md.warm_map_if_enabled(w_copy_root, ["prod.gd"], outcome_sink=sink_stale)
            _le.refresh_ledger = real_rl
            sink_fresh = []
            _md.warm_map_if_enabled(w_copy_root, None, outcome_sink=sink_fresh)
            assert len(sink_stale) == 1 and sink_stale[0]["fresh"] is True \
                and sink_stale[0]["already_fresh"] is False, sink_stale
            assert sink_stale[0].get("parallelism"), sink_stale
            assert len(sink_fresh) == 1 and sink_fresh[0]["already_fresh"] is True, sink_fresh
            assert _le.freshness_state(w_copy_root)["fresh"] is True
        finally:
            _le.refresh_ledger = real_rl
            _tf.env_subkeys = old_env_sub2
            if old_mode2 is None:
                os.environ.pop("GQT_ATTRIBUTION_MAP_MODE", None)
            else:
                os.environ["GQT_ATTRIBUTION_MAP_MODE"] = old_mode2
        print("PROBE B08-2 map_disclosure warm_map OK: stale_native_cycle_and_fresh_noop")

        # 18) B08-3a 门面与 MapView 原生账本入口（全部在旧图 IO 拦截开启下运行）
        from godot_qa_toolkit.attrmap import map_read as _mr, map_status as _ms
        from godot_qa_toolkit.attrmap import map_contract as _mc
        from godot_qa_toolkit.attrmap.map_view import MapView as _MV
        from godot_qa_toolkit import cli_measure_map as _cmm
        real_env_sub3 = _tf.env_subkeys
        real_rl3 = _le.refresh_ledger
        try:
            # 18a) map_read.view 与 MapView 公开方法（主夹具账本已 fresh）
            v = _mr.view(str(root))
            assert isinstance(v, _MV) and "doc" not in vars(v), vars(v)
            assert set(vars(v).keys()) == {"project_root", "map_path"}
            scripts, ambig = v.tests_for("systems/calc.gd")
            ltf = v.line_to_features("systems/calc.gd", 2)
            pinp = v.projection_inputs("systems/calc.gd")
            gg = v.gherkin_gate("systems/calc.gd")
            reds = v.executable_reds()
            assert isinstance(scripts, list) and isinstance(ambig, list), (scripts, ambig)
            assert isinstance(ltf, dict) and isinstance(pinp, list), (ltf, pinp)
            assert (gg is None or isinstance(gg, dict)) and isinstance(reds, dict)
            print("PROBE B08-3a map_read.view & MapView methods OK:",
                  "scripts=", scripts, "lines=", pinp)

            # 18b) map_status.status / map_preview_state
            st_b = _ms.status(str(root))
            assert st_b["present"] is True and st_b["fresh"] is True, st_b
            assert isinstance(st_b.get("view"), _MV) and "doc" not in vars(st_b["view"])
            mpv = _ms.map_preview_state(str(root), "systems/calc.gd")
            assert mpv == {"present": True, "fresh": True, "reason": "map_fresh"}, mpv
            print("PROBE B08-3a map_status.status & map_preview_state OK:",
                  st_b["fresh"], mpv["reason"])

            # 18c) map_contract.status / view / refresh fresh noop（原生短路零腿）
            mc_st = _mc.status(str(root))
            mc_v = _mc.view(str(root))
            assert mc_st["fresh"] is True and "doc" not in vars(mc_v)
            noop = _mc.refresh(str(root), None, timeout_s=120, shard_width=1, gherkin_shards=1)
            assert noop["fresh"] is True and noop["already_fresh"] is True, noop
            assert "doc" not in vars(noop["view"])
            print("PROBE B08-3a map_contract status/view/refresh fresh noop OK:",
                  noop["mode"] if "mode" in noop else noop["already_fresh"])

            # 18d) map_contract.refresh /tmp 非硬链 stale 原生续新（假 runner 走原生 refresh_cycle）
            _tf.env_subkeys = _seed_h.fake_env_subkeys
            s_proj = _seed_h.make_project(tmp, "b083_stale_src", files={
                "prod.gd": _seed_h.node_src(),
                "tests/unit/test_a.gd": _seed_h.gut_src(["test_a"]),
            }, features=())
            _seed_h.seed_ledger(s_proj, [
                _seed_h.make_rec(str(s_proj), "res://tests/unit/test_a.gd::test_a",
                                 "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
            ])
            s_copy = str(tmp / "b083_stale_copy")
            shutil.copytree(str(s_proj), s_copy, copy_function=shutil.copy2)
            (Path(s_copy) / "prod.gd").write_text(
                _seed_h.node_src() + "# b083 stale drift\n", encoding="utf-8")
            assert _le.freshness_state(s_copy)["fresh"] is False

            def _wrap_rl3(project_root, files=None, timeout_s=None, renew_budget_s=None, **kw):
                return _lcyc.refresh_cycle(
                    project_root, files, timeout_s, renew_budget_s=renew_budget_s,
                    runner=_FakeWarmRunner(lines={"prod.gd": [2]}), **kw)

            _le.refresh_ledger = _wrap_rl3
            out_stale = _mc.refresh(s_copy, None, timeout_s=120, shard_width=1, gherkin_shards=1)
            assert out_stale["fresh"] is True and out_stale["already_fresh"] is False, out_stale
            assert "doc" not in vars(out_stale["view"])
            assert _mc.status(s_copy)["fresh"] is True
            print("PROBE B08-3a map_contract.refresh stale native cycle OK:",
                  "already_fresh=", out_stale["already_fresh"], "fresh=", out_stale["fresh"])

            # 18e) cli_measure_map map-update 代表分支（fresh already_fresh 零新键 + stale 真跑腿）
            args_f = _cmm.argparse.Namespace(
                project_root=s_copy, timeout=120, renew_budget=None,
                shard_width=None, gherkin_shards=None)
            _le.refresh_ledger = real_rl3
            os.environ["GQT_GODOT_BIN"] = "/bin/sh"
            buf_f = io.StringIO()
            with _ctx.redirect_stdout(buf_f):
                rc_f = _cmm.cmd_measure_map_update(args_f)
            out_f = json.loads(buf_f.getvalue())
            assert rc_f == 0 and out_f["ok"] is True, out_f
            assert out_f["summary"]["already_fresh"] is True and "reason" not in out_f["summary"], out_f
            print("PROBE B08-3a cli_measure_map map-update fresh noop OK: rc=", rc_f)

            s_copy2 = str(tmp / "b083_stale_copy2")
            shutil.copytree(str(s_proj), s_copy2, copy_function=shutil.copy2)
            (Path(s_copy2) / "prod.gd").write_text(
                _seed_h.node_src() + "# b083 stale drift 2\n", encoding="utf-8")
            _le.refresh_ledger = _wrap_rl3
            args_s = _cmm.argparse.Namespace(
                project_root=s_copy2, timeout=120, renew_budget=None,
                shard_width=None, gherkin_shards=None)
            buf_s = io.StringIO()
            with _ctx.redirect_stdout(buf_s):
                rc_s = _cmm.cmd_measure_map_update(args_s)
            out_s = json.loads(buf_s.getvalue())
            assert rc_s == 0 and out_s["ok"] is True, out_s
            assert out_s["summary"]["already_fresh"] is False and out_s["summary"]["map_path"].endswith("ledger-v1"), out_s
            print("PROBE B08-3a cli_measure_map map-update stale native OK: rc=", rc_s,
                  "mode=", out_s["summary"]["mode"])
        finally:
            _le.refresh_ledger = real_rl3
            _tf.env_subkeys = real_env_sub3
            if old_gbin is None:
                os.environ.pop("GQT_GODOT_BIN", None)
            else:
                os.environ["GQT_GODOT_BIN"] = old_gbin
    finally:
        guard.uninstall()

    # 负控：拦截开启下旧层直调与旧图直写必须抓红。
    guard.install()
    try:
        from godot_qa_toolkit.attrmap import map_source
        from godot_qa_toolkit.attrmap import ledger_projection
        for fn in (map_source.load_map, map_source.read_map_doc_soft,
                   ledger_projection.export_legacy_map,
                   ledger_projection.project_legacy_doc,
                   ledger_projection.project_tables):
            try:
                fn(str(root), "x")
                raise AssertionError("negative control did not fire: "
                                     + getattr(fn, "__name__", str(fn)))
            except LegacyMapIOBlockedError:
                pass
        try:
            with open(root / ".qa-cache" / "attribution-map.json", "w",
                      encoding="utf-8") as f:
                f.write("{}")
            raise AssertionError("negative control did not fire: open(write)")
        except LegacyMapIOBlockedError:
            pass
        try:
            os.replace(root / "systems" / "calc.gd",
                       root / ".qa-cache" / "attribution-map.json.tmp.lock")
            raise AssertionError("negative control did not fire: os.replace")
        except LegacyMapIOBlockedError:
            pass
        print("NEGATIVE CONTROL OK: 7 channels all blocked")
    finally:
        guard.uninstall()

    # 无拦截对照：同样调用不再被拦（证明拦截真实生效、可恢复）。
    from godot_qa_toolkit.attrmap import map_source
    legacy_path = root / ".qa-cache" / "attribution-map.json"
    try:
        map_source.load_map(str(legacy_path))
        print("UNGUARDED CONTROL OK: load_map no longer blocked (file absent"
              " -> named failure path)")
    except LegacyMapIOBlockedError:
        raise AssertionError("guard leaked after uninstall")
    except Exception as e:
        print("UNGUARDED CONTROL OK: load_map raised named failure "
              f"({type(e).__name__}) — no longer LegacyMapIOBlockedError")
    shutil.rmtree(tmp, ignore_errors=True)
    print("B07A PROBE ALL GREEN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
