"""SEE-1594 §SPEC-025：coverage 由行级映射唯一真源驱动。

证明：
- 新鲜映射 → projection 的 covered 行集/覆盖率与行事实一致（parity）；
- 无映射 → fail-loud（绝不静默回退旧 direct GUT，且不 spawn godot）；
- 映射过期 → 走 resolve_selection 的增量刷新后重判（不是重跑 direct GUT）；
- 面过滤按路径边界匹配（目录不串相邻目录、单文件精确匹配）；
- 执行证据哨兵：probes_fired=0 且行事实非空 → run_error 拒绝可信分数；
- 畸形 arms_state / instrumentable_lines → 具名 run_error，不裸 traceback。
"""


from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.attrmap import map_build as amb

import tests.unit.attribution_fixtures as fx
import godot_qa_toolkit.gutexec.engine as inject
from godot_qa_toolkit.coverage.mapping import (CoverageMappingError,
                                                project_file_coverage)
from godot_qa_toolkit.coverage.runner import run_coverage

TARGET = "utils/t.gd"
IDENT_A = "test_a.gd::a"
IDENT_COMPAT = "test_a_compat.gd::c"
SRC = "extends RefCounted\n\nfunc f(a):\n\tif a > 0:\n\t\treturn 1\n\treturn 0\n"


def _no_godot(monkeypatch):
    monkeypatch.setattr(
        "godot_qa_toolkit.gutexec.engine.detect_binary_kind",
        lambda *a, **k: "linux")
    monkeypatch.setattr(
        "godot_qa_toolkit.gutexec.engine.godot_command",
        lambda: "godot")
    monkeypatch.setattr(
        "godot_qa_toolkit.mutation.identity.identity_pack",
        lambda *a, **k: {"kind": "linux"})


def _proj(tmp_path):
    proj = tmp_path / "proj"
    (proj / "utils").mkdir(parents=True)
    target = proj / "utils" / "t.gd"
    target.write_text(SRC, encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends Node\n", encoding="utf-8")
    return proj, target


def _install_map(proj: Path, covered_lines, *, probes_fired=640,
                 arms_state=None):
    """在账本种入行级探针记录（B07a 账本种子：等价 lines/probe 记录 +
    heads instrumentable_lines；arms_state 可注入畸形形态供哨兵测试）。"""
    fx.install_recipe(proj)
    rel = "utils/t.gd"
    fx.line_facts_map(proj, {IDENT_A: {rel: list(covered_lines)}},
                      instrumentable={rel: [2, 3]}, probes=probes_fired)
    if arms_state is not None:
        from godot_qa_toolkit.attrmap import ledger_store as ls
        cur = (ls.read_heads(str(proj)).get("meta") or {}).get("arms_state") or {}
        merged = ({**cur, **arms_state}
                  if isinstance(arms_state, dict) else arms_state)
        ls.put_records(str(proj), [], meta_updates={"arms_state": merged})
    return str(Path(proj) / ".qa-cache" / "ledger-v1")


def test_projection_from_fresh_map_parity(tmp_path, monkeypatch):
    proj, target = _proj(tmp_path)
    _no_godot(monkeypatch)
    _install_map(proj, covered_lines=[2])
    out = project_file_coverage(str(proj), str(target), binary_kind="linux")
    assert out["source"] == "line_mapping_projection"
    assert out["covered_lines"] == {2}
    assert out["instrumentable_lines"] == {2, 3}
    assert out["total_lines"] == 2 and out["covered_count"] == 1
    assert out["coverage_percent"] == 50.0
    assert out["coverage_percent"] == round(
        100.0 * out["covered_count"] / out["total_lines"], 2)


def test_fail_loud_without_map_no_godot(tmp_path, monkeypatch):
    proj, target = _proj(tmp_path)
    _no_godot(monkeypatch)
    spawned = []

    def _boom(*a, **k):
        spawned.append(a)
        raise AssertionError("direct GUT path must not run under mapping source")

    monkeypatch.setattr(inject, "spawn_godot", _boom)
    with pytest.raises(CoverageMappingError):
        project_file_coverage(str(proj), str(target), binary_kind="linux")
    assert spawned == []


def test_incremental_refresh_used_on_stale(tmp_path, monkeypatch):
    from godot_qa_toolkit.mutation import truth_select as truth

    proj, target = _proj(tmp_path)
    _install_map(proj, covered_lines=[2])
    target.write_text(SRC + "\n# changed\n", encoding="utf-8")
    calls = {"n": 0}

    def fake_increment(root, path, doc, rel, changed_extra=None, **kwargs):
        calls["n"] += 1
        _install_map(proj, covered_lines=[2])
        return True, None

    monkeypatch.setenv(ams.ENV_MODE, "auto")
    # §SPEC-035/S4：续新归 refresh 契约（resolve_selection 固定 renew=False）
    # ——stale 由 coverage 的 ensure 单一委托 refresh 走增量，不再由 resolve
    # 侧续新；P4a（§SPEC-005）起续新经显式 prepare_fn 注入——本测试直调
    # project_file_coverage，故以 refresh 桩作显式 prepare_fn 传入。
    def fake_refresh(root, files, timeout_s=600):
        fake_increment(root, None, None, files[0] if files else None)
        return {"fresh": True, "already_fresh": False, "view": None}

    out = project_file_coverage(str(proj), str(target), binary_kind="linux",
                                prepare_fn=fake_refresh)
    assert calls["n"] == 1, "stale map must go through incremental refresh, not re-GUT"
    assert out["coverage_percent"] == 50.0
    assert out["source"] == "line_mapping_projection"


def test_explicit_map_unusable_fail_loud(tmp_path, monkeypatch):
    proj, target = _proj(tmp_path)
    bad = proj / ".qa-cache" / "attribution-map.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("{ not a map", encoding="utf-8")
    _no_godot(monkeypatch)
    with pytest.raises(CoverageMappingError):
        project_file_coverage(str(proj), str(target), binary_kind="linux")


class TestBoundaryFaceFilter:
    """§SPEC-025：面过滤按路径边界匹配——目录不得前缀串到相邻目录，
    单 .gd 必须精确匹配；退回裸 startswith 会让这些用例变红。"""

    def _proj_with_adjacent_dirs(self, tmp_path):
        proj, target = _proj(tmp_path)
        (proj / "tests" / "unit_compat").mkdir(parents=True, exist_ok=True)
        (proj / "tests" / "unit_compat" / "test_a_compat.gd").write_text(
            "extends GutTest\n", encoding="utf-8")
        # 行事实：unit 面的测试覆盖行 2；相邻目录同前缀名脚本覆盖行 3
        fx.line_facts_map(
            proj, {IDENT_A: {"utils/t.gd": [2]},
                   IDENT_COMPAT: {"utils/t.gd": [3]}},
            instrumentable={"utils/t.gd": [2, 3]})
        return proj, target

    def test_directory_face_excludes_adjacent_dir(self, tmp_path, monkeypatch):
        _no_godot(monkeypatch)
        proj, target = self._proj_with_adjacent_dirs(tmp_path)
        out = project_file_coverage(str(proj), str(target),
                                    tests_glob="res://tests/unit/")
        assert out["covered_lines"] == {2}
        assert all("compat" not in s for s in out["scripts"])

    def test_single_file_face_is_exact_match(self, tmp_path, monkeypatch):
        _no_godot(monkeypatch)
        proj, target = self._proj_with_adjacent_dirs(tmp_path)
        out = project_file_coverage(
            str(proj), str(target), tests_glob="res://tests/unit/test_a.gd")
        assert out["covered_lines"] == {2}
        assert out["scripts"] == ["res://tests/unit/test_a.gd"]

    def test_startswith_regression_would_bleed(self, tmp_path, monkeypatch):
        """生产回归判别：驱动 project_file_coverage——unit_compat 的行事实
        （行 3）不得混入 unit 面（covered={2}）；回归到裸 startswith 时
        covered 变 {2,3}，本用例即红。"""
        _no_godot(monkeypatch)
        proj, target = self._proj_with_adjacent_dirs(tmp_path)
        from godot_qa_toolkit.coverage.mapping import project_file_coverage
        out = project_file_coverage(str(proj), str(target),
                                    tests_glob="res://tests/unit/")
        assert out["covered_lines"] == {2}
        assert out["coverage_percent"] == 50.0


class TestExecutionEvidenceSentinel:
    """§SPEC-025/027：probes_fired=0 且行事实非空（非 vacuous）→ 不得产出
    可信分数（run_error 域 JSON + 失败 evidence，不伪造）。"""

    def test_probes_zero_with_line_facts_is_run_error(self, tmp_path,
                                                      monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        _install_map(proj, covered_lines=[2], probes_fired=0)
        result = run_coverage(str(target), str(proj))
        assert result["ok"] is False
        assert result["summary"].get("run_error") is True
        assert "probes_fired=0" in result["summary"]["error"]

    def test_probes_missing_is_run_error(self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        # B07a：账本 arms_state.gut_full 注入缺 probes_fired 键形态
        _install_map(proj, [2], arms_state={"gut_full": {
            "state": "valid", "invalid_reason": None, "bundles": 1,
            "pairs": 1, "vacuous": False}})
        result = run_coverage(str(target), str(proj))
        assert result["ok"] is False
        assert result["summary"].get("run_error") is True
        assert "probes_fired" in result["summary"]["error"]


class TestMalformedArmsState:
    """§SPEC-025/027：畸形 arms_state（顶层非 dict、probes/pairs 非法）→
    具名 run_error + 失败 evidence，绝不裸 traceback。"""

    def _write_map_with_arms(self, proj, arms_state):
        return _install_map(proj, covered_lines=[2], arms_state=arms_state)

    def test_probes_fired_non_numeric_is_named_run_error(
            self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        self._write_map_with_arms(proj, {"gut_full": {
            "state": "valid", "invalid_reason": None, "bundles": 1,
            "pairs": 1, "probes_fired": "abc", "vacuous": False}})
        result = run_coverage(str(target), str(proj))
        assert result["ok"] is False
        assert result["summary"].get("run_error") is True
        assert ("malformed" in result["summary"]["error"]
                or "probes_fired" in result["summary"]["error"])

    def test_invalid_pairs_container_is_named_run_error(
            self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        self._write_map_with_arms(proj, {"gut_full": {
            "state": "valid", "invalid_reason": None,
            "bundles": {"x": 1},
            "pairs": 1, "probes_fired": 2, "vacuous": False}})
        result = run_coverage(str(target), str(proj))
        assert result["ok"] is False
        assert result["summary"].get("run_error") is True

    def test_arms_state_truthy_non_dict_is_named_run_error(
            self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        self._write_map_with_arms(proj, ["not", "a", "dict"])
        result = run_coverage(str(target), str(proj))
        assert result["ok"] is False
        assert result["summary"].get("run_error") is True


class TestMalformedInstrumentableLines:
    """§SPEC-025/027：map 顶层 instrumentable_lines 为 truthy 非 dict（如
    list）→ 具名 run_error/域错误，绝不裸 traceback。"""

    def test_top_level_truthy_non_dict_is_named_run_error(
            self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        _install_map(proj, covered_lines=[2])
        # B07a：账本 heads.instrumentable_lines 注入顶层非 dict 畸形形态
        heads_p = Path(proj) / ".qa-cache" / "ledger-v1" / "heads.json"
        heads = json.loads(heads_p.read_text(encoding="utf-8"))
        heads["instrumentable_lines"] = [2, 3]
        heads_p.write_text(json.dumps(heads, ensure_ascii=False),
                           encoding="utf-8")
        result = run_coverage(str(target), str(proj))
        assert result["ok"] is False
        assert result["summary"].get("run_error") is True
        # 具名域错误钉：错误必须出自顶层类型检查本体；投影兜底 AttributeError
        # 转发的 projection_failed 不满足（钉住 §SPEC-025/027 域命名）。
        assert "instrumentable_lines top-level malformed" in \
            result["summary"]["error"]


class TestRunCoverageMapping:
    """run_coverage 顶层契约（映射投影路径）。"""

    def test_projection_above_threshold_ok(self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        _install_map(proj, covered_lines=[2])
        result = run_coverage(str(target), str(proj), min_percent=50.0)
        assert result["ok"] is True
        assert result["summary"]["coverage_percent"] == 50.0
        assert result["summary"]["coverage_source"] == "line_mapping_projection"
        assert result["summary"]["probes_source"] == "map_arms_state"
        assert result["summary"]["probes_fired"] == 640
        assert result["summary"]["hits_lines"] == [2]

    def test_below_threshold_fails(self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        _install_map(proj, covered_lines=[2])
        result = run_coverage(str(target), str(proj), min_percent=80.0)
        assert result["ok"] is False
        assert result["failures"]
        assert "below threshold" in result["failures"][0]["reason"]

    def test_vacuous_no_executable_lines(self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        target.write_text("extends RefCounted\n", encoding="utf-8")
        _no_godot(monkeypatch)
        result = run_coverage(str(target), str(proj))
        assert result["ok"] is True
        assert result["summary"].get("vacuous") is True

    def test_zero_real_file_write(self, tmp_path, monkeypatch):
        proj, target = _proj(tmp_path)
        _no_godot(monkeypatch)
        _install_map(proj, covered_lines=[2])
        before = target.read_bytes()
        run_coverage(str(target), str(proj), min_percent=50.0)
        assert target.read_bytes() == before


# ─────────── SEE-1782 §SPEC-009：prepare_fn 注入契约补严 ───────────
def test_prepare_fn_missing_fails_named(tmp_path, monkeypatch):
    """续新需要且未透传 prepare_fn → 具名 prepare_fn missing（不得落成
    调用 None 的 TypeError）。"""
    proj, target = _proj(tmp_path)
    monkeypatch.setenv(ams.ENV_MODE, "auto")
    with pytest.raises(CoverageMappingError) as ei:
        project_file_coverage(str(proj), str(target), binary_kind="linux")
    assert "prepare_fn missing" in str(ei.value), str(ei.value)


def test_prepare_fn_receives_target_path_and_default_timeout(
        tmp_path, monkeypatch):
    """续新调用 prepare_fn(root, [target], timeout_s=600) ——目标路径与
    默认超时都必须如实透传（空路径列表会让续新建错地图）。"""
    proj, target = _proj(tmp_path)
    _install_map(proj, covered_lines=[2])
    target.write_text(SRC + "\n# changed\n", encoding="utf-8")
    monkeypatch.setenv(ams.ENV_MODE, "auto")
    calls = []

    def fake_refresh(root, files, timeout_s=0):
        calls.append((root, files, timeout_s))
        _install_map(proj, covered_lines=[2])
        return {"fresh": True, "already_fresh": False, "view": None}

    out = project_file_coverage(
        str(proj), str(target), binary_kind="linux",
        prepare_fn=fake_refresh)
    assert out["source"] == "line_mapping_projection"
    assert len(calls) == 1, calls
    assert calls[0][0] == str(proj.resolve())
    assert calls[0][1] == [str(target.resolve())]
    assert calls[0][2] == 600
