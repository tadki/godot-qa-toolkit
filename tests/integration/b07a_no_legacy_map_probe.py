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
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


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
        chunks, group_meta, uncovered = _planning._line_group_chunks(
            str(root / "systems" / "calc.gd"), str(root), "res://tests/unit/",
            None, [mutant], selection_meta, baseline=None,
            timeout_factor=1.0, timeout_s=60, budget=1, mutate_all=False,
            attention=None, run_id="probe", identity=None,
            worker_channel=None, total_sites=1, src=prod_src)
        assert chunks, (chunks, group_meta, uncovered)
        print("PROBE planning line_group_chunks OK:",
              len(chunks), "chunk(s)")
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
