"""C3-R13 退回1/2：map 源下的入口行为。

退回1：续新失败四类（建图 / 全量重建 / 增量 / map 不可读）在四入口
（默认行、fn、full、--tests）都回到具名 JSON、零 traceback。
退回2：改 csv 后的入口测试在 map 源下真跑（不靠 conftest 的 cold 形态），
断言落在结果上（JSON ok、mutant 数 > 0、stderr 无 production content
drift），run 期 refresh 调用数为 0；只设 GQT_GODOT_BIN 时也执行。
"""

import json
import shutil


from pathlib import Path


from godot_qa_toolkit import cli_preflight
import pytest

from tests.support.real_godot import (  # SEE-1658 期A 单源
    gut_addon_src as _find_gut,
    require_real_godot,
)
# ---------------------------------------------------------------- 退回1 组
_MAP_SOURCE_ENV = {
    "GQT_ATTRIBUTION_MAP_MODE": "auto",
    "GQT_MUTATION_BASELINE_SOURCE": "map",
}


def _bare_project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "project.godot").write_text("config_version=5\n")
    (proj / "src" / "calc.gd").write_text(
        "extends RefCounted\nfunc f(a):\n\treturn a\n")
    return proj


def _run_entry(proj: Path, extra: list, monkeypatch) -> tuple:
    """四入口共用：map 源下跑 cli.main，返回 (rc, stdout, stderr)。"""
    import io
    from contextlib import redirect_stdout, redirect_stderr

    import godot_qa_toolkit.cli as cli_mod

    for k, v in _MAP_SOURCE_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(cli_preflight, "_bootstrap_import_or_contract",
                        lambda *a, **k: None)
    argv = ["mutation", str(proj / "src" / "calc.gd"),
            "--project-root", str(proj), *extra]
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_mod.main(argv)
    return rc, out.getvalue(), err.getvalue()


def _assert_named_json(rc, out, err, entry: str) -> None:
    assert rc == 1, f"{entry}: 续新失败应以 1 退出，实际 {rc}"
    assert "Traceback" not in err, f"{entry}: stderr 出现 traceback\n{err}"
    payload = json.loads(out)          # 必须是单个可解析 JSON
    assert payload.get("tool") == "mutation", entry
    assert payload.get("ok") is False, entry
    summary = payload.get("summary") or {}
    assert summary.get("error") or payload.get("failures"), entry


ENTRIES = [
    ("default", []),
    ("fn", ["--select", "fn"]),
    ("full", ["--select", "full"]),
    ("tests", ["--tests", "res://tests/a"]),
]


@pytest.mark.parametrize("entry,extra", ENTRIES)
@pytest.mark.parametrize("exc_name", [
    "baseline_build_failed",     # 建图失败（_prepare_build_missing）
    "baseline_full_failed",      # 全量重建失败（_prepare_full_rebuild）
    "baseline_increment_failed",  # 增量失败（_prepare_increment_renewal）
    "map_unreadable",            # map 不可读（refresh 内 load_map）
])
def test_renewal_failure_named_json_all_entries(
        entry, extra, exc_name, tmp_path, monkeypatch):
    """续新失败四类 × 四入口：具名 JSON、零 traceback、退出码 1。"""
    proj = _bare_project(tmp_path)
    import godot_qa_toolkit.cli as cli_mod
    import godot_qa_toolkit.attrmap.map_contract as mc
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError

    def failing_refresh(*_a, **_k):
        if exc_name == "map_unreadable":
            raise mc.MapContractError(
                "refresh failed (map unreadable): bad json")
        raise BaselineSourceError(
            f"prepare renewal failed ({exc_name}): injected")

    monkeypatch.setattr(mc, "refresh", failing_refresh)
    rc, out, err = _run_entry(proj, extra, monkeypatch)
    _assert_named_json(rc, out, err, entry)


# ---------------------------------------------------------------- 退回2 组
def _build_project_files(proj: Path) -> None:
    """真 Godot 小项目文件组装（不含引擎导入；导入由模板工厂单点执行）。"""
    gut = _find_gut()
    assert gut is not None, "real GUT addon unavailable"
    (proj / "src").mkdir(parents=True)
    (proj / "data").mkdir()
    (proj / "tests" / "a").mkdir(parents=True)
    (proj / "tests" / "fill").mkdir(parents=True)
    (proj / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="r13"\n'
        'config/features=PackedStringArray("4.6")\n')
    (proj / "src" / "calc_sign.gd").write_text(
        "extends RefCounted\nfunc sign(x: int) -> int:\n\tif x > 0:\n"
        "\t\treturn 1\n\tif x < 0:\n\t\treturn -1\n\treturn 0\n\n"
        "func gate(v: int) -> bool:\n\tif v >= 10:\n\t\treturn true\n"
        "\treturn false\n")
    (proj / "data" / "table.csv").write_text("k,v\n")
    # KOL 约定（2026-11-13）：数据表 csv 显式声明 importer="keep"。没有
    # 声明的裸 csv 会被 Godot 套缺省的翻译表导入器，改动后的首次导入以
    # `Condition "bucket_table_size == 0"` 中途失败并使派生文件落定时间
    # 不定（SEE-1702 D-003 闪红的触发源；KOL 仓 29 张数据表全部声明
    # keep，无裸 csv，该错误在真实项目里不会出现）。
    (proj / "data" / "table.csv.import").write_text('[remap]\n\nimporter="keep"\n')
    # KOL 形态：csv_translation 导入器 → Godot 生成 .translation 侧车，
    # 侧车纳入 map 内容指纹（R10 退回2 的漂移来源）。
    (proj / "data" / "i18n.csv").write_text("KEY,text\nHELLO,Hello\n")
    (proj / "data" / "i18n.csv.import").write_text(
        '[remap]\n\nimporter="csv_translation"\ntype="Translation"\n'
        '\n[deps]\n\nfiles=[]\n\ndest_files=["res://data/i18n.en.translation"]\n'
        '\n[params]\n\ncompress=true\ndelimiter=0\n')
    (proj / ".gqt-scope.json").write_text(
        '{"production": {"include": [{"kind": "dir", "value": "src"},'
        ' {"kind": "dir", "value": "data"}]}}')
    (proj / ".gutconfig.json").write_text(
        '{"dirs": ["res://tests/a", "res://tests/fill"],'
        ' "include_subdirs": false, "prefix": "test_"}')
    (proj / "tests" / "a" / "test_green.gd").write_text(
        'extends GutTest\nconst C = preload("res://src/calc_sign.gd")\n'
        "func test_pos():\n\tassert_eq(C.new().sign(5), 1)\n"
        "func test_neg():\n\tassert_eq(C.new().sign(-5), -1)\n"
        "func test_zero():\n\tassert_eq(C.new().sign(0), 0)\n")
    for i in range(3):
        (proj / "tests" / "fill" / f"test_fill_{i:02d}.gd").write_text(
            "extends GutTest\nfunc test_fill():\n\tassert_eq(1, 1)\n")
    shutil.copytree(gut, proj / "addons" / "gut")
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata

    install_recipe(proj)
    ensure_addon_metadata(proj)


@pytest.fixture(scope="module")
def map_source_template(tmp_path_factory):
    """只读模板工厂（SEE-1684 A2/S3 白名单）：项目文件 + 引擎导入一次
    （模板级独立 HOME 根），冻结只读；不预跑任何 mutation——两条用例
    各自从「已导入、无 map」状态出发，在自己的克隆上重走建图。"""
    godot = require_real_godot()
    root = tmp_path_factory.mktemp("r13proj_tpl") / "proj"
    _build_project_files(root)
    from tests.support.real_godot import build_real_project_template, \
        engine_subprocess_env
    tpl = build_real_project_template(
        root, godot_bin=godot, timeout=600,
        env=engine_subprocess_env(
            extra={"PYTHONPATH": "src", "GQT_GODOT_BIN": godot},
            home_root=tmp_path_factory.mktemp("r13home_tpl")))
    yield tpl
    tpl.release()


@pytest.fixture
def map_source_project(map_source_template, tmp_path):
    """每条用例一份真拷贝（同文件用例互不共享可变状态；csv 覆写与
    建图产物都落在克隆上）。"""
    return map_source_template.clone(tmp_path / "proj"), \
        map_source_template.godot_bin


def _run_map_source_mutation(proj: Path, extra: list, monkeypatch) -> tuple:
    """map 源下 in-process 跑 mutation；返回 (rc, out, err, refresh_count)。"""
    import io
    from contextlib import redirect_stdout, redirect_stderr

    import godot_qa_toolkit.cli as cli_mod
    import godot_qa_toolkit.attrmap.map_contract as mc

    for k, v in _MAP_SOURCE_ENV.items():
        monkeypatch.setenv(k, v)
    calls: list = []
    orig = mc.refresh

    def counting(*a, **k):
        calls.append(1)
        return orig(*a, **k)

    monkeypatch.setattr(mc, "refresh", counting)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_mod.main(
            ["mutation", "src/calc_sign.gd", "--mutate-all", "--budget",
             "60", "--timeout", "120", "--project-root", str(proj), *extra])
    return rc, out.getvalue(), err.getvalue(), len(calls)


def _assert_first_mutation_ok(rc, out, err, refresh_count, entry):
    # 结果判据（C3-R13）：rc 1 在有 survived 的合法结果里也成立，故不
    # 单靠 rc；error 为空 + mutant 数 > 0 + 无 run 期漂移 + 零 run 期续新。
    assert rc in (0, 1), f"{entry}: unexpected rc {rc}"
    payload = json.loads(out)
    summary = payload.get("summary") or {}
    assert not summary.get("error"), f"{entry}: {summary.get('error')}"
    assert summary.get("mutants", 0) > 0, f"{entry}: {summary}"
    assert "production content drift" not in err, f"{entry}: run 期漂移\n{err}"
    # prepare 续新恰一次；run 期零续新
    assert refresh_count == 1, f"{entry}: refresh={refresh_count}"



@pytest.mark.real_godot
def test_full_entry_map_source_first_mutation_after_csv_change(
        map_source_project, monkeypatch):
    """--select full（10 mutant > jobs 上限 8，并行信封）：改 csv 后第一条
    一次成功、run 期零续新。"""
    proj, _godot = map_source_project
    (proj / "data" / "table.csv").write_text("k,v,changed\n")
    (proj / "data" / "i18n.csv").write_text("KEY,text\nHELLO,Hi\n")
    rc, out, err, n = _run_map_source_mutation(
        proj, ["--select", "full", "--auto-prepare", "--jobs", "4"],
        monkeypatch)
    _assert_first_mutation_ok(rc, out, err, n, "full")



@pytest.mark.real_godot
def test_tests_entry_map_source_first_mutation_after_csv_change(
        map_source_project, monkeypatch):
    """--tests res://tests/fill/（mutants ≤ 上限，串行派发）：改 csv 后
    第一条一次成功、run 期零续新。

    原子化前置重建（SEE-1684 R1 返修）：共享夹具时代本用例接续的是
    前序用例留下的旧地图——再改 csv 走的是**增量续新**分支
    （csv_translation 侧车纳入内容指纹的漂移来源）。克隆化后先在
    模板原始 csv 上建一次图（等价于旧地图在场），再执行用例体；
    断言一字未改、不新增 assert。"""
    proj, _godot = map_source_project
    for _k, _v in _MAP_SOURCE_ENV.items():
        monkeypatch.setenv(_k, _v)
    monkeypatch.setenv("GQT_GODOT_BIN", _godot)
    from godot_qa_toolkit.attrmap.map_contract import refresh as _map0
    _map0(str(proj), ["src/calc_sign.gd"], timeout_s=500)
    (proj / "data" / "table.csv").write_text("k,v,changed2\n")
    (proj / "data" / "i18n.csv").write_text("KEY,text\nHELLO,Hey\n")
    rc, out, err, n = _run_map_source_mutation(
        proj, ["--tests", "res://tests/fill/", "--auto-prepare",
               "--jobs", "16"],
        monkeypatch)
    _assert_first_mutation_ok(rc, out, err, n, "tests")
    # 分支级判别（SEE-1695 §SPEC-007，M4 QA O2）：内容检测链三点齐断时
    # refresh 锁内复检 fresh 即合并返回，用例对断言集空过——台账必须
    # 证明续新真的发生、走的是增量分支，且由本次 csv 内容漂移触发。
    doc = json.loads(
        (proj / ".qa-cache" / "attribution-map.json").read_text(
            encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    changed = (inc.get("changed_files") or {}).get("content_changed") or []
    assert "data/table.csv" in changed and "data/i18n.csv" in changed, \
        changed


# ---------------------------------------------------------------- 钉子组
def test_cold_route_no_gut_run_before_first_mutant(monkeypatch):
    """Owner 定案 6 钉子：cold 车道目标、map 里有红测时，第一个 mutant
    之前不启动任何 GUT 运行。"""
    from types import SimpleNamespace

    import godot_qa_toolkit.mutation.runner as runner_mod

    gut_runs: list = []

    def fake_run_gut_on_project(*_a, **_k):
        gut_runs.append(1)
        return 0, ""

    def fake_single_mutant(_m, *_a, **_k):
        return {"verdict": "survived", "reason": "stub"}

    monkeypatch.setattr(runner_mod, "_run_gut_on_project",
                        fake_run_gut_on_project)
    monkeypatch.setattr(runner_mod, "_run_single_mutant",
                        fake_single_mutant)
    slot = SimpleNamespace(root=str(tmp_dir()))

    class _StubReporter:
        def record(self, *_a, **_k):
            pass

    reporter = _StubReporter()
    red_pairs = [("res://tests/b/test_red_always.gd", "test_red_always")]
    m = SimpleNamespace(stable_id="m1")
    raw = runner_mod._run_cold_legs(
        "src/calc_sign.gd", "/tmp/fake-proj", "extends Node\n", None,
        [m], None, {"test_red_always"}, True, slot, "auto",
        "src/calc_sign.gd", "res://src/calc_sign.gd",
        lambda: None, reporter, None, {}, {},
        direct_scripts=["res://tests/b/test_red_always.gd"],
        red_pairs=red_pairs)
    assert gut_runs == []
    assert len(raw) == 1


def tmp_dir() -> str:
    import tempfile

    return tempfile.mkdtemp()
