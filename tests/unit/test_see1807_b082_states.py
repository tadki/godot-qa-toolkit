"""SEE-1807 B08-2：runner_dryrun 预览/map_bytes、plancheck freshness_state 与 map_disclosure 原生预热测试（≤18 条）。

全部经公开入口（`cli.main` dry-run、`plancheck.static_plan`、`map_disclosure.*` 与
`ledger_entry` 公开门面）驱动，只引用公开名（E4a 零新增），零 skip、零 `--test_filter`。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import map_disclosure as md
from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.mutation import plancheck
from tests.support import ledger_seed as seed


def _mk_dry_project(tmp_path: Path, name: str = "dp", *, with_ledger: bool = True) -> Path:
    proj = tmp_path / name
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok():\n\tpass\n", encoding="utf-8")
    (proj / "calc.gd").write_text(
        "func add(a, b):\n\treturn a + b\n", encoding="utf-8")
    if with_ledger:
        from tests.unit.attribution_fixtures import write_map
        write_map(proj, {"calc.gd": ["test_hit.gd::test_ok"]},)
    return proj


def _run_dry_summary(proj: Path, capsys) -> dict:
    from godot_qa_toolkit import cli
    rc = cli.main(["mutation", str(proj / "calc.gd"),
                   "--project-root", str(proj), "--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0, (rc, captured.err, captured.out[:500])
    return json.loads(captured.out)["summary"]


def test_dry_run_map_state_fresh_from_ledger(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    proj = _mk_dry_project(tmp_path)
    s = _run_dry_summary(proj, capsys)
    ms = s["execution_plan_meta"]["map_state"]
    assert ms["present"] is True and ms["fresh"] is True
    assert ms["reason"] == "map_fresh"


def test_dry_run_map_preview_missing_state(tmp_path):
    from godot_qa_toolkit.mutation import runner_dryrun
    proj = _mk_dry_project(tmp_path, "miss_prev", with_ledger=False)
    st = runner_dryrun.dry_run_map_preview(str(proj))
    assert st == {"present": False, "fresh": None, "reason": "map_missing"}


def test_dry_run_map_preview_stale_state_prefix(tmp_path):
    from godot_qa_toolkit.mutation import runner_dryrun
    proj = _mk_dry_project(tmp_path, "stale_prev", with_ledger=True)
    (proj / "calc.gd").write_text(
        "func add(a, b):\n\treturn a - b\n", encoding="utf-8")
    st = runner_dryrun.dry_run_map_preview(str(proj), str(proj / "calc.gd"))
    assert set(st) == {"present", "fresh", "reason"}
    assert st["present"] is True and st["fresh"] is False
    assert st["reason"].startswith("map_stale:") and len(st["reason"]) > len("map_stale:")


def test_dry_run_map_preview_unusable_state(tmp_path, monkeypatch):
    from godot_qa_toolkit.mutation import runner_dryrun
    proj = _mk_dry_project(tmp_path, "unus_prev", with_ledger=True)

    def _boom(*a, **k):
        raise RuntimeError("probe boom")

    with monkeypatch.context() as m:
        m.setattr(le, "freshness_state", _boom)
        st = runner_dryrun.dry_run_map_preview(str(proj))
    assert st == {"present": True, "fresh": None, "reason": "map_unusable"}


def test_dry_run_map_bytes_is_ledger_info_not_path_stat(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    proj = _mk_dry_project(tmp_path)
    # 放一个与 map 标识无关的假大文件，确保口径不取任何 Path.stat 大小
    decoy = proj / ".qa-cache" / "decoy-dir-size.bin"
    decoy.parent.mkdir(parents=True, exist_ok=True)
    decoy.write_bytes(b"x" * 99991)
    s = _run_dry_summary(proj, capsys)
    scale = s["selection_scale"]
    mb = scale["map_bytes"]
    assert isinstance(mb, int) and mb > 0 and mb != 99991
    expected_bytes = len(json.dumps(
        le.record_query(str(proj))["records"],
        sort_keys=True, ensure_ascii=False).encode("utf-8"))
    assert mb == expected_bytes, (mb, expected_bytes)


def _map_warning(plan: dict) -> list:
    return [p for p in plan["problems"]
            if p["code"] == "attribution_map_missing_or_stale"]


def _pl_project(tmp_path: Path, name: str) -> Path:
    proj = seed.make_project(tmp_path, name, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
    }, features=())
    return proj


def test_plancheck_fresh_stale_missing_three_states(monkeypatch, tmp_path):
    monkeypatch.setenv("GQT_GODOT_BIN", "/bin/sh")
    seed.install_fake_env(monkeypatch)

    # 1) fresh 种子账本 → 无 map warning
    p_fresh = _pl_project(tmp_path, "fresh")
    rec = seed.make_rec(str(p_fresh), "res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(p_fresh, [rec])
    w_fresh = _map_warning(plancheck.static_plan(str(p_fresh), str(p_fresh / "prod.gd")))
    assert w_fresh == []

    # 2) stale 账本（生产文件改内容）→ P1 warning、present=True fresh=False、source 按 P13
    p_stale = _pl_project(tmp_path, "stale")
    rec2 = seed.make_rec(str(p_stale), "res://tests/unit/test_a.gd::test_a",
                         "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(p_stale, [rec2])
    (p_stale / "prod.gd").write_text("extends Node\n# drift\n", encoding="utf-8")
    w_stale = _map_warning(plancheck.static_plan(str(p_stale), str(p_stale / "prod.gd")))
    assert len(w_stale) == 1 and w_stale[0]["level"] == "P1"
    assert w_stale[0]["source"] == ".qa-cache/ledger-v1 (ledger)"
    ev_s = w_stale[0]["evidence"]
    assert set(ev_s) == {"present", "fresh", "reason", "would_refresh",
                         "last_cost", "estimated_cost"}
    assert ev_s["present"] is True and ev_s["fresh"] is False
    assert isinstance(ev_s["reason"], str) and ev_s["reason"]
    assert ev_s["last_cost"] is not None

    # 3) 无账本（盘上放旧 JSON 也不读）→ present=False fresh=False、would_refresh=create
    p_missing = _pl_project(tmp_path, "missing")
    mp = p_missing / ".qa-cache" / "attribution-map.json"
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text('{"test_verdicts": {}}', encoding="utf-8")
    w_miss = _map_warning(plancheck.static_plan(str(p_missing), str(p_missing / "prod.gd")))
    assert len(w_miss) == 1 and w_miss[0]["source"] == ".qa-cache/ledger-v1 (ledger)"
    ev_m = w_miss[0]["evidence"]
    assert set(ev_m) == set(ev_s)
    assert ev_m["present"] is False and ev_m["fresh"] is False
    assert ev_m["would_refresh"] == "create"


def test_warm_map_off_mode_skips_refresh(monkeypatch, tmp_path):
    monkeypatch.setenv(ams.ENV_MODE, "off")
    calls = []
    monkeypatch.setattr(le, "refresh_ledger",
                        lambda *a, **k: calls.append((a, k)))
    md.warm_map_if_enabled(str(tmp_path), ["prod.gd"], outcome_sink=[])
    assert calls == []


def test_warm_map_refresh_ledger_outcome_keys_and_sink(monkeypatch, tmp_path):
    monkeypatch.setenv(ams.ENV_MODE, "auto")
    sentinel = {
        "fresh": True, "already_fresh": False,
        "parallelism": {"shard_width": 3, "shard_width_source": "t",
                        "gherkin_shards": 2, "gherkin_shards_source": "t"},
    }
    calls = []

    def _spy(*args, **kwargs):
        calls.append((args, kwargs))
        return sentinel

    monkeypatch.setattr(le, "refresh_ledger", _spy)
    sink = []
    md.warm_map_if_enabled(str(tmp_path), ["a.gd"], outcome_sink=sink)
    md.warm_map_if_enabled(str(tmp_path), ["a.gd"], timeout_s=17, outcome_sink=sink)
    assert len(calls) == 2
    assert calls[0][1] == {"intolerant_config": None}
    assert calls[1][1] == {"timeout_s": 17, "intolerant_config": None}
    assert sink == [sentinel, sentinel]
    summary = {}
    md.project_parallelism_keys(summary, sink[0])
    assert summary["shard_width"] == 3 and summary["gherkin_shards"] == 2
    assert "global_godot_slots" in summary


def test_warm_map_prewarm_hooks_and_error_policy(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv(ams.ENV_MODE, "auto")
    refresh_calls = []
    monkeypatch.setattr(le, "refresh_ledger",
                        lambda *a, **k: refresh_calls.append(1) or {"parallelism": {}})
    pre_calls = []

    def _pre_ok(root):
        pre_calls.append(root)

    def _pre_bad(root):
        raise RuntimeError("prewarm boom")

    md.warm_map_if_enabled(str(tmp_path), [], do_prewarm=True, prewarm_fn=_pre_ok,
                           swallow_prewarm_errors=False, outcome_sink=[])
    assert pre_calls == [str(tmp_path)] and len(refresh_calls) == 1

    md.warm_map_if_enabled(str(tmp_path), [], do_prewarm=True, prewarm_fn=_pre_bad,
                           swallow_prewarm_errors=True, outcome_sink=[])
    assert "prewarm flow error (before refresh): prewarm boom" in capsys.readouterr().err
    assert len(refresh_calls) == 2

    with pytest.raises(RuntimeError, match="prewarm boom"):
        md.warm_map_if_enabled(str(tmp_path), [], do_prewarm=True, prewarm_fn=_pre_bad,
                               swallow_prewarm_errors=False, outcome_sink=[])
    assert len(refresh_calls) == 2


def test_warm_map_real_native_cycle_already_fresh_has_parallelism(monkeypatch, tmp_path):
    seed.install_fake_env(monkeypatch)
    monkeypatch.setenv(ams.ENV_MODE, "auto")
    proj = seed.make_project(tmp_path, "warm_real", files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
    }, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [rec])
    sink = []
    md.warm_map_if_enabled(str(proj), None, outcome_sink=sink)
    assert len(sink) == 1
    out = sink[0]
    assert out["already_fresh"] is True and out["fresh"] is True
    assert isinstance(out.get("parallelism"), dict) and out["parallelism"]
    assert {"shard_width", "gherkin_shards"} <= set(out["parallelism"])
    assert {"fresh", "already_fresh", "parallelism", "executor"} <= set(out)
