"""SEE-1733 ①f —— §SPEC-018(a)/§SPEC-005 真机三形态：用例把变异体造成的
报错全部置 handled、断言值与原实现相同（Owner 案例形态：空引用报错后
`float(null)=0.0` 恰好与原实现同值）。三种形态在基点（master `6eee0fa`，
无 J 判定机制）survived，交付头 killed（报错差集；证书
`ownership_source=runtime_error_diff`）：

- 形态一：串行冷直驱（`GQT_MUTATION_WORKER=0` + `--tests` 单片
  `--jobs 1`）——冷通道直驱宿主 marker 记录 + 地图源基线；
- 形态二：默认并行 worker 通道（parity 腿基线 + 腿响应报错记录）；
- 形态三：`--lines` 寻址（Owner 案例的命令形态；选择目录面冷直驱 +
  地图源基线）。

真机取证纪律：项目真拷贝在 pytest tmp（/tmp）下、HOME/XDG/TMPDIR 经
`engine_subprocess_env` 单源隔离、源仓只读。每个用例用全新项目（零
复用清单），击杀为当轮实跑而非复用。conftest 的快车道默认（归属映射
关 / 判定基线回 cold / 零自动导入）对 real_godot 用例同样生效，本文件
按 test_c2_verdict_source_see1631 的专属覆盖先例显式恢复生产默认。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

from tests.support.real_godot import (  # noqa: E402
    engine_import_project, require_gut_addon_src)
from tests.support.real_forms import (  # noqa: E402
    apply_env as _apply_env, isolated_env as _isolated_env)

PRICING_GD = (
    "extends RefCounted\n"
    "\n"
    "func price(tiers: Dictionary) -> float:\n"
    "\tvar row = tiers.get(\"q3\")\n"
    "\tif row == null or row.is_empty():\n"
    "\t\treturn 0.0\n"
    "\treturn float(row[\"mult\"])\n")

TEST_GD = (
    "extends GutTest\n"
    "# Owner 案例形态：变异体（or→and 空引用报错）的报错全部置 handled、\n"
    "# 断言值与原实现相同（float(null) == 0.0）。\n"
    "func test_missing_q3_yields_zero_without_crash() -> void:\n"
    "\tvar pricer = load(\"res://src/pricing.gd\").new()\n"
    "\tvar et = load(\"res://addons/gut/utils.gd\").get_error_tracker()\n"
    "\tvar v = pricer.price({\"q2\": {\"mult\": 2.0}})\n"
    "\tfor tid in et.errors.items.keys():\n"
    "\t\tfor e in et.errors.items[tid]:\n"
    "\t\t\te.handled = true\n"
    "\tassert_eq(float(v), 0.0)\n")


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut",
                    dirs_exist_ok=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\n"
        f"config/name=\"{root.name}\"\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        json.dumps({"dirs": ["res://tests"], "include_subdirs": True,
                    "should_exit": True}) + "\n", encoding="utf-8")
    # recipe 的严格单根要求 gqt_gherkin 面在场（harness.gd + 至少一个
    # .feature）；最小桩即可过 recipe 校验，gherkin 臂 compile invalid 被
    # O-6/决策 25 容忍——GUT 臂照常装填（本用例只消费 GUT 臂）。
    gk = root / "addons" / "gqt_gherkin"
    (gk / "features").mkdir(parents=True)
    (gk / "features" / "probe.feature").write_text(
        "Feature: probe\n  Scenario: trivial\n    Given nothing\n",
        encoding="utf-8")
    (gk / "harness.gd").write_text("extends Node\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "pricing.gd").write_text(PRICING_GD, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_pricing.gd").write_text(TEST_GD,
                                                    encoding="utf-8")
    return root


def _run_mutation(root: Path, extra: list[str], monkeypatch,
                  tmp_path: Path, extra_env: "dict[str, str] | None" = None
                  ) -> tuple:
    env = _isolated_env(tmp_path)
    godot_bin = env["GQT_GODOT_BIN"]
    engine_import_project(root, godot_bin=godot_bin, env=env)
    _apply_env(monkeypatch, env)
    # conftest 快车道默认 → 恢复生产默认（归属映射 auto / 判定基线默认 /
    # 自动导入开）。
    from godot_qa_toolkit.mutation import truth_select
    monkeypatch.delenv(truth_select.ENV_MODE, raising=False)
    monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)
    for key, value in (extra_env or {}).items():
        monkeypatch.setenv(key, value)
    from godot_qa_toolkit.cli import main
    from tests.support.r6_replay_flow import (
        RegisteredGlobalsEnv, _registered_globals_raw)

    # G5 协议：产品 mutation 运行会重绑登记全局
    # `_FACE_SCRIPT_BY_BASENAME`（`_core_setup` 的基点既有行为）——
    # 协议窗结束前按进窗基线还原，探针的 before/after 口径闭合。
    baseline = _registered_globals_raw()
    buf = io.StringIO()
    err = io.StringIO()
    t0 = time.monotonic()
    with RegisteredGlobalsEnv(baseline):
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            rc = main(["mutation", "src/pricing.gd",
                       "--project-root", str(root),
                       "--timeout", "120", *extra])
    seconds = round(time.monotonic() - t0, 1)
    return rc, json.loads(buf.getvalue()), err.getvalue(), seconds


def _assert_error_diff_killed(payload: dict, stderr: str, *,
                              map_baseline: bool, worker: bool = False,
                              jobs_serial: bool = False,
                              lines_line: int | None = None,
                              require_certs: bool = True) -> None:
    """交付头判据：两个 or→and/==≠ 位点全杀、击杀来源是报错差集。"""
    s = payload.get("summary") or {}
    assert s.get("survived") == 0, json.dumps(
        {"survived": s.get("survived"), "survivors": s.get("survivors")},
        ensure_ascii=False)
    assert s.get("killed") == 2 and s.get("mutants") == 2, \
        json.dumps({k: s.get(k) for k in ("killed", "mutants", "executed")})
    assert s.get("error_diff_killed", 0) >= 1, (
        "击杀来源必须是报错差集（用例把报错全置 handled、断言仍通过）；"
        f"stderr 尾: {stderr[-600:]}")
    if require_certs:
        certs = s.get("killed_by_certificates") or []
        srcs = [c["killed_by"][0].get("ownership_source")
                for c in certs if c.get("killed_by")]
        assert srcs and all(x == "runtime_error_diff" for x in srcs), \
            f"证书 ownership_source 必须是 runtime_error_diff：{srcs}"
        names = [c["killed_by"][0].get("test_name") for c in certs
                 if c.get("killed_by")]
        assert all(n == "test_missing_q3_yields_zero_without_crash"
                   for n in names), names
    if map_baseline:
        assert "verdict baseline sourced from attribution map" in stderr, (
            "地图源形态必须实证判定基线来自地图："
            f"{stderr[-800:]}")
    if worker:
        wc = s.get("worker_channel") or {}
        assert wc.get("route") == "worker", wc
    else:
        wc = s.get("worker_channel") or {}
        assert wc.get("route") != "worker", wc
    if jobs_serial:
        assert s.get("jobs") == 1
    if lines_line is not None:
        sel = (s.get("execution_plan") or {}).get("selection") or {}
        tsel = sel.get("test_selection") or {}
        assert tsel.get("lines") == [lines_line], tsel.get("lines")


@pytest.mark.real_godot
def test_serial_cold_direct_drive_kills_via_error_diff(tmp_path,
                                                       monkeypatch):
    """形态一：串行冷直驱（GQT_MUTATION_WORKER=0、--tests 单片、
    --jobs 1；直驱宿主 marker 记录 + 地图源基线）。"""
    root = _make_project(tmp_path)
    rc, payload, err, seconds = _run_mutation(
        root, ["--tests", "res://tests/test_pricing.gd", "--jobs", "1"],
        monkeypatch, tmp_path, extra_env={"GQT_MUTATION_WORKER": "0"})
    print(f"serial-cold-map seconds={seconds}")
    assert rc == 0 and payload.get("ok") is True, payload.get("failures")
    _assert_error_diff_killed(payload, err, map_baseline=True,
                              jobs_serial=True)


@pytest.mark.real_godot
def test_default_parallel_worker_channel_kills_via_error_diff(tmp_path,
                                                              monkeypatch):
    """形态二：默认并行（worker 通道；parity 腿基线 + 腿响应报错记录）。"""
    root = _make_project(tmp_path)
    rc, payload, err, seconds = _run_mutation(
        root, ["--tests", "res://tests/test_pricing.gd"],
        monkeypatch, tmp_path)
    print(f"parallel-worker seconds={seconds}")
    assert rc == 0 and payload.get("ok") is True, payload.get("failures")
    # worker 腿的基线 = parity 腿捕获（原实现直驱记录）；地图源随图
    # 证书在 prepare 自动建图后照常签发。
    _assert_error_diff_killed(payload, err, map_baseline=False,
                              worker=True)


@pytest.mark.real_godot
def test_lines_addressed_map_source_kills_via_error_diff(tmp_path,
                                                         monkeypatch):
    """形态三：`--lines` 寻址（Owner 案例的命令形态；选择目录面冷直驱
    + 地图源基线）。"""
    root = _make_project(tmp_path)
    rc, payload, err, seconds = _run_mutation(
        root, ["--lines", "5", "--jobs", "1"], monkeypatch, tmp_path,
        extra_env={"GQT_MUTATION_WORKER": "0"})
    print(f"lines-map seconds={seconds}")
    assert rc == 0 and payload.get("ok") is True, payload.get("failures")
    _assert_error_diff_killed(payload, err, map_baseline=True,
                              jobs_serial=True, lines_line=5)


@pytest.mark.real_godot
def test_increment_renewal_keeps_error_surface_as_dict(tmp_path,
                                                        monkeypatch):
    """DEF-5（QA 第四轮，HIGH）：全量建图 → 追加一个测试（改测试选面）→
    增量续新——报错面两次都是**字典**：图里不得出现 `null`（契约只有
    「字典（含已知空集 {}）/ 键缺席（不可得）」两态），且续新后仍可得
    （键在场）——地图源的报错差集击杀才有基线。

    修前读数（`436b85e`）：全量后 `{}`，增量续新后 `null`（续新腿的
    报错记录未随 fresh 边事实集上行 → merge 判不可得 → 落键点写 null）。
    """
    root = _make_project(tmp_path)
    env = _isolated_env(tmp_path)
    godot_bin = env["GQT_GODOT_BIN"]
    engine_import_project(root, godot_bin=godot_bin, env=env)
    _apply_env(monkeypatch, env)
    # conftest 快车道默认 → 恢复生产默认（归属映射 auto / 判定基线默认 /
    # 自动导入开）。
    from godot_qa_toolkit.mutation import truth_select
    monkeypatch.delenv(truth_select.ENV_MODE, raising=False)
    monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)
    from godot_qa_toolkit.cli import main

    def _map_gut_errors() -> tuple:
        doc = json.loads((root / ".qa-cache" / "attribution-map.json")
                         .read_text(encoding="utf-8"))
        arm = (doc.get("arms") or {}).get("gut_full") or {}
        return ("gut_errors" in arm, arm.get("gut_errors", "<absent>"))

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["measure", "map-update", "--project-root", str(root),
              "--timeout", "240"])
    present, value = _map_gut_errors()
    assert present and isinstance(value, dict), \
        f"全量建图后的报错面必须是字典：present={present} value={value!r}"

    # 追加一个测试脚本 → 测试选面变了 → 下一次 map-update 走增量续新
    (root / "tests" / "test_appended.gd").write_text(
        "extends GutTest\n"
        "func test_appended_case() -> void:\n"
        "\tvar p = load(\"res://src/pricing.gd\").new()\n"
        "\tassert_eq(p.price({\"q3\": {\"mult\": 2.0}}), 2.0)\n",
        encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["measure", "map-update", "--project-root", str(root),
              "--timeout", "240"])
    present2, value2 = _map_gut_errors()
    assert present2, "增量续新后报错面键必须仍在（可得）"
    assert isinstance(value2, dict), \
        f"增量续新后报错面必须是字典（修前为 null）：{value2!r}"
    # R-8：第二次 map-update 确实走了增量续新并真的更新了地图（修前
    # 只看地图形态、不验续新真的发生）。
    payload2 = json.loads(buf.getvalue())
    summary2 = payload2.get("summary") or {}
    assert summary2.get("mode") == "increment", \
        f"第二次 map-update 必须走增量续新（R-8）：{summary2}"
    assert summary2.get("map_updated") is True, \
        f"增量续新必须真的更新了地图：{summary2}"
    assert summary2.get("already_fresh") is False, \
        f"本次必须有真实动作（already_fresh=false）：{summary2}"
