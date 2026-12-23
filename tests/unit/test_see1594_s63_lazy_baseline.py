"""SEE-1594 S6.3：产品映射构建路径的懒基线门控反例（§SPEC-060a/064b）。

方案 A 必须落在产品面：`run_measurement`（measure run --test-attribution
引擎）与 `amb.ensure_map`（gqt mutation 默认路径）共享测量层
懒获取 helper——不再只由 harness 自建基线。反例矩阵：

- 基线吸收 → 臂有效、map 原生携带 baseline_failures_meta；
- 懒获取到的新增失败 → 臂 invalid 具名（fail-closed 不弱化）；
- 基线获取失败（无运行流）→ fail-loud 具名 stderr + 臂保持 invalid；
- 显式 --baseline-failures 优先（懒获取零触发）；
- 绿臂零额外 GUT（懒获取零触发）；
- ensure_map 入口：懒吸收后 map 可用；新增失败仍 fail-loud。
"""

from __future__ import annotations

import json
import re
import subprocess as sp
import sys
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.attrmap import map_build as amb

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tests.support.s63_lazy_baseline import (  # noqa: F401 — 单源回导
    TARGET_SRC,
    _FAIL_FLOW,
    LazyScenarioGodot,
    _map_doc,
    _recipe,
    _restore_subprocess,
    _targets,
    project,
)
from godot_qa_toolkit.measurement.orchestrator import (
    REPORT_VERSION,
    run_measurement,
)

class TestS63LazyBaselineRunMeasurement:
    def test_absorbed_arm_valid_and_map_meta(self, project, tmp_path):
        """基线吸收 → 臂 valid、零新增；map 原生携带懒获取 meta。"""
        fake = LazyScenarioGodot(project, scenario="absorb")
        sp.run = fake
        out = tmp_path / "map.json"
        report = run_measurement(project, _targets(project),
                                 _recipe(project, tmp_path),
                                 test_attribution=True, attribution_out=str(out))
        gut = report["arms"][0]
        assert gut["state"] == "valid", gut["invalid_reason"]
        assert gut["test_failures"]["new"] == []
        assert gut["test_failures"]["observed"] == ["test_font_row"]
        assert len(fake.lazy_calls) == 1, "懒获取恰好一次（观测到失败才触发）"
        doc = _map_doc(tmp_path)
        meta = doc.get("baseline_failures_meta")
        assert meta and meta["method"] == "uninstrumented_run"
        assert meta["lazy"] is True and meta["count"] >= 1
        assert len(meta["sha256"]) == 64 and meta["wall_s"] >= 0

    def test_new_failure_invalid_named(self, project, tmp_path):
        """SEE-1623 H5 改约：懒基线实测外的插桩失败 = 实测证明「未插桩
        通过、插桩失败」→ suspected_instrumentation_intolerance 车道
        （不污染 new_failures 门禁；基线内既有失败照常吸收）。"""
        fake = LazyScenarioGodot(project, scenario="new_failure")
        sp.run = fake
        report = run_measurement(project, _targets(project),
                                 _recipe(project, tmp_path),
                                 test_attribution=True,
                                 attribution_out=str(tmp_path / "map.json"))
        gut = report["arms"][0]
        assert gut["state"] == "valid", gut["invalid_reason"]
        assert gut["test_failures"]["new"] == []
        assert "res://tests/unit/test_game.gd::test_font_row" \
            in gut["test_failures"]["instrumentation_intolerant"]
        # SEE-1631：默认双臂恢复——ok 跟随 gherkin 臂有效性（无 Godot
        # 形态下 validator 预检缺二进制 → 臂具名 invalid → union 未认证；
        # suspected 车道判定（上方断言）不依赖 union 结果）
        gherkin_arm = next((a for a in report["arms"]
                            if isinstance(a, dict)
                            and a.get("arm") == "gherkin"), {})
        assert report["ok"] is (gherkin_arm.get("state") == "valid")

    def test_acquisition_fail_fail_loud(self, project, tmp_path, capsys):
        """基线获取失败（无运行流）→ 具名 stderr、臂保持 invalid，
        不按空基线静默转绿。"""
        fake = LazyScenarioGodot(project, scenario="garbage")
        sp.run = fake
        report = run_measurement(project, _targets(project),
                                 _recipe(project, tmp_path),
                                 test_attribution=True,
                                 attribution_out=str(tmp_path / "map.json"))
        gut = report["arms"][0]
        assert gut["state"] == "invalid"
        assert gut["test_failures"]["new"] == ["test_font_row"]
        err = capsys.readouterr().err
        assert "lazy baseline acquisition failed" in err
        doc = _map_doc(tmp_path)
        assert "baseline_failures_meta" not in doc

    def test_explicit_baseline_priority_no_lazy(self, project, tmp_path):
        """显式 baseline_failures 参数优先——懒获取零触发；
        meta method=explicit_param。"""
        fake = LazyScenarioGodot(project, scenario="absorb")
        sp.run = fake
        run_measurement(project, _targets(project),
                        _recipe(project, tmp_path), test_attribution=True,
                        attribution_out=str(tmp_path / "map.json"),
                        baseline_failures={
                            ("res://tests/unit/test_game.gd", "test_font_row"),
                            ("", "test_font_row")})
        assert fake.lazy_calls == [], "显式基线在场时不得懒获取"
        meta = _map_doc(tmp_path).get("baseline_failures_meta")
        assert meta and meta["method"] == "explicit_param"
        # SEE-1623 M8：同一失败的双形态按身份规范化，计数不翻倍。
        assert meta["count"] == 1

    def test_explicit_baseline_nonabsorbing_no_lazy(self, project, tmp_path):
        """显式基线在场但不吸收观测失败 → 懒获取零触发（显式提供即终局，
        不二次兜底），观测失败保持具名新增、臂 invalid。"""
        fake = LazyScenarioGodot(project, scenario="absorb")
        sp.run = fake
        report = run_measurement(project, _targets(project),
                                 _recipe(project, tmp_path),
                                 test_attribution=True,
                                 attribution_out=str(tmp_path / "map.json"),
                                 baseline_failures={("", "test_other_fail")})
        assert fake.lazy_calls == [], \
            "显式基线在场（即使未吸收）不得懒获取"
        meta = _map_doc(tmp_path).get("baseline_failures_meta")
        assert meta and meta["method"] == "explicit_param"
        gut = report["arms"][0]
        assert gut["state"] == "invalid"
        assert gut["test_failures"]["new"] == ["test_font_row"]

    def test_green_arm_zero_extra_gut(self, project, tmp_path):
        """绿臂（零观测失败）→ 懒获取零触发（不给正常仓加基线成本）。"""
        fake = LazyScenarioGodot(project, scenario="absorb")
        sp.run = fake

        orig = fake.__class__.__call__

        def all_pass(self, *a, **k):
            argv = list(a[0])
            cmd = " ".join(argv)
            if "gut_cmdln.gd" in cmd and "-gpre_run_script=" in cmd:
                self.calls.append(argv)
                self._write_sinks(k.get("env") or {})
                return self._resp(0, "[Passed]\nRun Summary\n")
            return orig(self, *a, **k)

        fake.__class__.__call__ = all_pass
        try:
            report = run_measurement(project, _targets(project),
                                     _recipe(project, tmp_path),
                                     test_attribution=True,
                                     attribution_out=str(tmp_path / "map.json"))
        finally:
            fake.__class__.__call__ = orig
        assert report["arms"][0]["state"] == "valid"
        assert fake.lazy_calls == [], "绿臂零额外 GUT（懒获取不触发）"
        assert "baseline_failures_meta" not in _map_doc(tmp_path)


class TestS63LazyBaselineMergeGuard:
    """门控守卫单元面：_lazy_baseline_merge 触发条件逐参钉死
    （acceptance 臂永不懒获取；gut_full 观测到失败才触发）。"""

    def _drive(self, monkeypatch, *, name):
        from godot_qa_toolkit.measurement import arms as arms_mod
        calls: list[list[str]] = []

        def _spy_acquire(root, gut_args, timeout_s):
            calls.append(list(gut_args))
            return set(), {"method": "uninstrumented_run", "lazy": True,
                           "count": 0, "sha256": "0" * 64, "wall_s": 0.0}

        # P4b（r2.7）：唯一实现迁 measurement/baseline——打点随迁到
        # 被调方真实查找的模块属性（arms._lazy_baseline_merge 延迟
        # import 自 baseline）
        monkeypatch.setattr(
            "godot_qa_toolkit.measurement.baseline."
            "acquire_lazy_baseline", _spy_acquire)
        out = arms_mod._lazy_baseline_merge(
            name, Path("/proj"),
            {"gut_face": {"dirs": ["res://tests/"]}}, 60,
            {("res://t/g.gd", "test_x"), ("", "test_x")},
            set(), set(), {("res://t/g.gd", "test_x"), ("", "test_x")},
            None, None)
        return calls, out

    def test_gherkin_arm_never_lazy_acquires(self, monkeypatch):
        """acceptance 臂不取懒基线——其失败保持可见（债归独立 issue）；
        门控守卫按臂名拒绝，而非依赖观测面巧合为空。"""
        calls, (eff, meta, new_pairs, suspected) = self._drive(
            monkeypatch, name="gherkin")
        assert calls == [], "acceptance 臂不得触发懒获取"
        assert meta is None
        assert new_pairs, "acceptance 臂失败保持未吸收"
        assert suspected == set(), "acceptance 臂失败不入不耐受车道"

    def test_gut_full_arm_lazy_acquires_on_failure(self, monkeypatch):
        """对照：同参数下 gut_full 臂懒获取触发（守卫差异仅在臂名）。
        SEE-1623 H5：懒基线实测（0 失败对）后仍新增的失败迁出
        new_failures、入疑似不耐受车道（身份规范化为归因形态）。"""
        calls, (_eff, meta, np, suspected) = self._drive(
            monkeypatch, name="gut_full")
        assert len(calls) == 1, "gut_full 臂观测到失败时懒获取恰一次"
        assert meta and meta["lazy"] is True
        assert np == set(), "疑似不耐受不污染 new_failures 门禁"
        assert suspected == {("res://t/g.gd", "test_x")}, \
            "双身份形态只保留归因形态"


class TestS63EnsureMapEntry:
    @pytest.fixture(autouse=True)
    def _auto_mode(self, monkeypatch):
        from godot_qa_toolkit.mutation import truth_select as ts
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        ams._fresh_recipe_hash.cache_clear()
        ams._test_scripts_by_name.cache_clear()

    def test_ensure_map_lazy_build_usable(self, project, tmp_path,
                                           monkeypatch):
        """mutation 默认路径（ensure_map）：基线红经 §SPEC-PREFLIGHT
        预检具名暴露 + 显式放行——基线结果复用给 arms（P4 零懒获取），
        插桩臂失败被显式基线吸收，map 建成可用、臂 valid、meta 在场。"""
        monkeypatch.delenv("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE",
                       raising=False)
        fake = LazyScenarioGodot(project, scenario="absorb")
        sp.run = fake
        from godot_qa_toolkit.attrmap.map_build import ensure_map
        out = ensure_map(project, _targets(project))
        assert out and Path(out).is_file()
        doc = json.loads(Path(out).read_text(encoding="utf-8"))
        assert (doc["arms_state"]["gut_full"]["state"]) == "valid"
        meta = doc.get("baseline_failures_meta")
        # SEE-1631 §SPEC-019：无前置预检——既有失败在臂门控内经懒基线
        # 吸收（meta method=uninstrumented_run lazy=True，含 pairs），并
        # 标 partial（excluded_tests 具名在场）
        assert meta and meta["method"] == "uninstrumented_run"
        assert meta.get("lazy") is True
        assert meta.get("count", 0) >= 1 and "pairs" in meta
        assert meta.get("status") == "partial", \
            "既有失败吸收 = 基线 meta 标 partial"

    def test_ensure_map_all_green_no_preflight_uninstrumented_run(
            self, project, tmp_path, monkeypatch):
        """SEE-1631 §SPEC-019 进程账（全绿场景）：构建第一个 gut_cmdln
        调用即插桩形态，零前置未插桩 GUT、零懒获取；臂超时沿用参数来源
        （无预检校准）。"""
        monkeypatch.delenv("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE",
                           raising=False)
        monkeypatch.setenv("GQT_MEASUREMENT_ARM_TIMEOUT_S", "123")
        fake = LazyScenarioGodot(project, scenario="green")
        sp.run = fake
        from godot_qa_toolkit.attrmap.map_build import ensure_map
        out = ensure_map(project, _targets(project))
        assert out and Path(out).is_file()
        gut_calls = [a for a in fake.calls
                     if "gut_cmdln.gd" in " ".join(a)]
        assert gut_calls, "至少一次插桩 GUT"
        assert "-gpre_run_script=" in " ".join(gut_calls[0]), \
            "首个 GUT 必须是插桩形态（无前置未插桩基线）"
        assert fake.lazy_calls == [], "全绿场景零懒获取"
        doc = json.loads(Path(out).read_text(encoding="utf-8"))
        assert doc["arms_state"]["gut_full"]["state"] == "valid"
        bfm = doc.get("baseline_failures_meta")
        assert bfm is None, "全绿构建无基线 meta（§SPEC-019 无预检）"

    def test_ensure_map_fail_on_red_refuses_install(self, project,
                                                    tmp_path, monkeypatch):
        """SEE-1631 §SPEC-019：显式 fail-on-red = 拒绝安装该 map 的
        fail-loud（默认路径是吸收标 partial 照常安装）；约定路径零残留。"""
        monkeypatch.setenv("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE", "1")
        fake = LazyScenarioGodot(project, scenario="absorb")
        sp.run = fake
        from godot_qa_toolkit.attrmap.map_source import \
            MutationSelectionError
        from godot_qa_toolkit.attrmap.map_build import ensure_map

        with pytest.raises(MutationSelectionError) as ei:
            ensure_map(project, _targets(project))
        assert "fail_on_red_baseline" in str(ei.value)
        default_map = project / ".qa-cache" / "attribution-map.json"
        assert not default_map.exists(), "拒绝安装 = 约定路径零残留"

    def test_ensure_map_new_failure_routes_to_intolerance_lane(
            self, project, tmp_path, monkeypatch, capsys):
        """SEE-1631 §SPEC-019/017：插桩红 + 未插桩绿 = 疑似插桩不耐受——
        具名车道 + 声明草稿（stderr），臂保持 valid，map 照常安装（不再
        建图期 fail-loud）。"""
        monkeypatch.delenv("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE",
                           raising=False)
        fake = LazyScenarioGodot(project, scenario="new_failure")
        sp.run = fake
        from godot_qa_toolkit.attrmap.map_build import ensure_map
        out = ensure_map(project, _targets(project))
        assert out and Path(out).is_file()
        doc = json.loads(Path(out).read_text(encoding="utf-8"))
        assert doc["arms_state"]["gut_full"]["state"] == "valid", \
            "疑似插桩不耐受车道：臂保持 valid"
        err = capsys.readouterr().err
        assert "--intolerant-tests" in err, "处置选项 stderr 披露"
        # SEE-1717 M-1：草稿不再内联 stderr——走证据文件（自含忽略），
        # stderr 一行指向文件；车道名单在草稿文件与 report 具名车道里。
        assert "declaration draft written to" in err, "草稿走证据文件"
        gut = doc["arms"]["gut_full"] if isinstance(
            doc.get("arms"), dict) else {}
        draft_file = project / ".qa-cache" / "gqt-intolerance-draft.json"
        assert draft_file.is_file(), "具名红对在草稿文件里（结构化通道）"
        assert "test_font_row" in draft_file.read_text(encoding="utf-8")


def test_report_version_pinned():
    assert REPORT_VERSION == "measurement-report/3"
