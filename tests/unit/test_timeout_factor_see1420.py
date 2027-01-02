"""§SPEC-1420-02：--timeout-factor F（默认 2.0 不动）覆盖 _TIMEOUT_SCALE。

定案 §一 L5（小改采纳）：adaptive timeout = max(timeout_s, baseline×F+1)；
默认 2.0 与现行语义逐位一致；UB 默认 10 不抄；超时语义保持 gqt
（timeout≠killed）。F 不进 resume key（定案 D6 负面清单）。
"""

from godot_qa_toolkit.mutation import runner_plan  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）
from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import sys
from pathlib import Path

import pytest


from godot_qa_toolkit.mutation import runner as mrunner
from tests.support.gut_leg_fake import install_role_leg as _install_role_leg
from tests.support.gut_leg_fake import install_logical_clock as _install_logical_clock

TARGET_SRC = (
    "func add(a, b):\n"
    "\tif a < b:\n"
    "\t\treturn a + b\n"
    "\treturn b\n"
)


def _write_project(tmp_path, src=TARGET_SRC):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text(src)
    return proj, target


class TestAdaptiveTimeoutFormula:
    def test_default_factor_is_module_scale(self):
        # max(60, 50×2.0+1) = 101
        assert mrunner.adaptive_timeout_for(50.0, 60, None) == 101

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            import time as _t
            proj, target = _mkmp(_hwork / 'p')

            def _leg(req):
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setenv('GQT_ATTRIBUTION_MAP_MODE', 'off')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                mp.setattr(_t, 'monotonic', lambda: 1000.0)
                res = _run_mut(target, proj, budget=1, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=False)
            finally:
                mp.undo()
            samples = []
            for fp in _P(proj).rglob('gqt-mutation-file-timing.json'):
                doc = _json.loads(fp.read_text(encoding='utf-8'))

                def _walk(o):
                    if isinstance(o, dict):
                        if 'channel' in o and 'executed' in o:
                            samples.append(o)
                        for v in o.values():
                            _walk(v)
                    elif isinstance(o, list):
                        for x in o:
                            _walk(x)
                _walk(doc)
            assert len(samples) > 0, samples
            assert all(('step_s' not in smp for smp in samples)) is True, samples
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            from godot_qa_toolkit.gutexec import diagnostics_ledger as _dl
            proj, target = _mkmp(_hwork / 'p')
            _dl.clear('mutation')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setenv('GQT_ATTRIBUTION_MAP_MODE', 'off')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', lambda req: _mlr(0, 'run line\n[ERROR]: probe_unique_diag_8848\n', stdout='run line\n[ERROR]: probe_unique_diag_8848\n'))
                _run_mut(target, proj, budget=2, timeout_s=30, select_mode='full', jobs=1, worker_channel=False)
            finally:
                mp.undo()
            led = _dl.snapshot('mutation')
            assert any(('probe_unique_diag_8848' in str(e.get('text', '')) for e in led)) is True, led
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

    def test_explicit_factor_overrides_scale(self):
        # max(60, 50×3.0+1) = 151
        assert mrunner.adaptive_timeout_for(50.0, 60, 3.0) == 151

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')

            def _leg(req):
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, stdout=_CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                res = _run_mut(target, proj, budget=6, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=False)
            finally:
                mp.undo()
            s = res['summary']
            assert s['eta_actual']['channel'] == 'serial', s['eta_actual'].get('channel')
            samples = []
            for fp in _P(proj).rglob('gqt-mutation-file-timing.json'):
                doc = _json.loads(fp.read_text(encoding='utf-8'))

                def _walk(o):
                    if isinstance(o, dict):
                        if 'channel' in o and 'executed' in o:
                            samples.append(o)
                        for v in o.values():
                            _walk(v)
                    elif isinstance(o, list):
                        for x in o:
                            _walk(x)
                _walk(doc)
            assert len(samples) > 0, samples
            assert all((smp.get('channel') == 'serial' for smp in samples)) is True, samples
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')
            flags = []

            def _leg(req):
                flags.append(req.raise_on_timeout)
                return _mlr(0, _CALC_PASS, status='passed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setenv('GQT_ATTRIBUTION_MAP_MODE', 'off')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                _run_mut(target, proj, budget=2, timeout_s=30, select_mode='full', jobs=1, worker_channel=False)
            finally:
                mp.undo()
            assert len(flags) > 0, flags
            assert all((f is True for f in flags)) is True, flags
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

    def test_never_below_explicit_timeout(self):
        # 只放大不收紧：派生值低于显式 timeout 时显式值赢
        assert mrunner.adaptive_timeout_for(0.5, 60, 3.0) == 60

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')

            def _leg(req):
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                res = _run_mut(target, proj, budget=6, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=False, command_started_monotonic=_time.monotonic() - 100.0)
            finally:
                mp.undo()
            el = float(((res['summary'].get('eta_dynamic') or {}).get('final') or {}).get('elapsed_s') or 0.0)
            assert el > 50.0, el
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')
            dh_flags = []

            def _leg(req):
                rroot = _P(str(req.project_root))
                dh_flags.append(len(list(rroot.glob('.gqt_direct_host_*.gd'))) > 0)
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setenv('GQT_ATTRIBUTION_MAP_MODE', 'auto')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                _run_mut(target, proj, budget=6, timeout_s=30, select_mode='full', jobs=1, worker_channel=False)
            finally:
                mp.undo()
            assert len(dh_flags) > 0, dh_flags
            assert any(dh_flags) is False, dh_flags
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

    def test_zero_elapsed_falls_back_to_explicit(self):
        assert mrunner.adaptive_timeout_for(0.0, 60, 2.0) == 60

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError as _BSE
            proj, target = _mkmp(_hwork / 'p')

            def _leg(req):
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, stdout=_CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'map')
                mp.setenv('GQT_ATTRIBUTION_MAP_MODE', 'auto')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                with _pytest.raises(_BSE):
                    _run_mut(target, proj, budget=4, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=False)
            finally:
                mp.undo()
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')
            pre_red = {'rc': 1, 'tail': _CALC_FAIL, 'elapsed': 0.01}
            p_args = {'budget': 4, 'timeout_s': 30, 'jobs': 1, 'worker_channel': False, 'kill_bail': True, 'precomputed_baseline': pre_red, 'break_on_baseline_failure': False, 'tests_glob': 'res://tests/test_calc.gd', 'select_mode': 'fn', 'select_lines': [3]}

            def _warm_leg(req):
                ok = _ibc()
                return _mlr(0 if ok else 1, _CALC_PASS if ok else _CALC_FAIL, stdout=_CALC_PASS if ok else _CALC_FAIL)
            try:
                mpw = _pytest.MonkeyPatch()
                mpw.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mpw.setenv('GQT_ATTRIBUTION_MAP_MODE', 'off')
                mpw.setattr('godot_qa_toolkit.gutexec.cold.run_once', _warm_leg)
                wp = dict(p_args)
                wp.pop('precomputed_baseline', None)
                _run_mut(target, proj, **wp)
            finally:
                mpw.undo()

            def _entry_files():
                return sorted((str(fp.relative_to(proj)) for fp in _P(proj).rglob('*.json') if 'gqt-mutation-resume' in str(fp) and fp.name != 'manifest.json'))
            before_n = len(_entry_files())
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setenv('GQT_ATTRIBUTION_MAP_MODE', 'off')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', lambda req: _mlr(1, _CALC_FAIL, stdout=_CALC_FAIL, status='failed'))
                _run_mut(target, proj, **p_args)
            finally:
                mp.undo()
            after_n = len(_entry_files())
            assert before_n > 0, before_n
            assert after_n == 0, (before_n, after_n)
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)


class TestTimeoutFactorEndToEnd:
    def test_summary_adaptive_timeout_reflects_factor(self, tmp_path,
                                                      monkeypatch):
        proj, target = _write_project(tmp_path)
        captured = {"timeouts": []}

        def fake_baseline(root, tests_glob, timeout_s):
            return (0, "baseline ok", 50.0)

        def fake_gut(root, timeout_s=60, tests_glob=None):
            captured["timeouts"].append(timeout_s)
            return (0, "all passed")

        clock = _install_logical_clock(monkeypatch)
        _install_role_leg(monkeypatch, "baseline", fake_baseline, clock=clock)
        _install_role_leg(monkeypatch, "gut", fake_gut)
        # timeout_s 显式给 60：本用例验 factor 推导，不依赖 CLI 默认值
        # （SEE-1606 起 mutation 默认 600）。
        r = runner_batch.run_mutation(str(target), str(proj), budget=4,
                                 timeout_s=60,
                                 tests_glob="res://tests/",
                                 timeout_factor=3.0)
        assert r["summary"]["adaptive_timeout_s"] == 151
        # baseline 之后的每个 mutant 轮都用放大后的上限
        assert captured["timeouts"] and all(
            t == 151 for t in captured["timeouts"])

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')

            def _leg(req):
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                res = _run_mut(target, proj, budget=6, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=True)
            finally:
                mp.undo()
            s = res['summary']
            assert s.get('scoped') is False, s.get('scoped')
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')

            def _leg(req):
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, stdout=_CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                res = _run_mut(target, proj, budget=6, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=False)
            finally:
                mp.undo()
            s = res['summary']
            assert s.get('total_sites') is None, s.get('total_sites')
            assert s.get('executed') is None, s.get('executed')
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

    def test_default_behavior_unchanged_without_flag(self, tmp_path,
                                                     monkeypatch):
        proj, target = _write_project(tmp_path)
        clock = _install_logical_clock(monkeypatch)
        _install_role_leg(monkeypatch, "baseline", lambda root, tests_glob, timeout_s:
                            (0, "baseline ok", 50.0), clock=clock)
        _install_role_leg(monkeypatch, "gut", lambda root, timeout_s=60, tests_glob=None:
                            (0, "all passed"))
        r = runner_batch.run_mutation(str(target), str(proj), budget=4,
                                 timeout_s=60,
                                 tests_glob="res://tests/")
        # factor 默认 2.0 不动：max(60, 50×2.0+1) = 101（timeout_s 显式 60，
        # 与 SEE-1606 的 CLI 默认 600 解耦）
        assert r["summary"]["adaptive_timeout_s"] == 101

        # 接线守卫（§SPEC-008）：shadowio 查找点改经定义模块后，公开入口
        # acquire_lazy_baseline → shadowio._run_one_gut 确实到达 cold.run_once。
        from godot_qa_toolkit.measurement.baseline import acquire_lazy_baseline as _alb
        from tests.support.gut_leg_fake import make_leg_result as _make_leg_result
        _gp = tmp_path / "wg-proj"
        (_gp / "addons" / "gut").mkdir(parents=True)
        (_gp / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        _calls_g: list = []

        def _gleg(req):
            _calls_g.append(req)
            return _make_leg_result(
                0, "* test_g\n\t\ttest_g [Passed]\n",
                stdout="* test_g\n\t\ttest_g [Passed]\n")

        monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _gleg)
        _alb(_gp, ["-gdir=res://tests"], 30)
        assert len(_calls_g) == 1
        assert _calls_g[0].project_root == str(_gp)

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')
            t2 = _P(proj) / 'calc_str.gd'
            t2.write_text('extends RefCounted\nfunc add() -> String:\n\treturn "a" + "b"\n', encoding='utf-8')
            t_test = _P(proj) / 'tests' / 'test_calc.gd'
            t_test.write_text('extends GutTest\nfunc test_add():\n\tpreload("res://calc_str.gd")\n', encoding='utf-8')
            target = str(t2)

            def _leg(req):
                return _mlr(0, _CALC_PASS, stdout=_CALC_PASS, status='passed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setenv('GQT_ATTRIBUTION_MAP_MODE', 'auto')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                res = _run_mut(target, proj, budget=50, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=True)
            finally:
                mp.undo()
            s = res['summary']
            assert s.get('operator_type_filter') == {'EQ_AOR_STRING_CONCAT': 3}, s.get('operator_type_filter')
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)

        import time as _time
        import json as _json
        from pathlib import Path as _P
        import pytest as _pytest
        from godot_qa_toolkit.mutation.runner import run_mutation as _run_mut
        from tests.support.arm_leg_driver import make_mini_mutation_project as _mkmp
        from tests.support.gut_leg_fake import make_leg_result as _mlr, in_baseline_context as _ibc
        _CALC_FAIL = 'res://tests/test_calc.gd\n* test_add\n[Failed] test_add\nRun Summary\n'
        _CALC_PASS = 'res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n'
        _hwork = _P(__import__('tempfile').mkdtemp(prefix='h_rm_'))
        try:
            proj, target = _mkmp(_hwork / 'p')

            def _leg(req):
                if _ibc():
                    return _mlr(0, _CALC_PASS, status='passed')
                return _mlr(1, _CALC_FAIL, stdout=_CALC_FAIL, status='failed')
            try:
                mp = _pytest.MonkeyPatch()
                mp.setenv('GQT_MUTATION_BASELINE_SOURCE', 'cold')
                mp.setattr('godot_qa_toolkit.gutexec.cold.run_once', _leg)
                res = _run_mut(target, proj, budget=6, timeout_s=30, select_mode='full', jobs=1, worker_channel=False, dry_run=False)
            finally:
                mp.undo()
            s = res['summary']
            assert (s.get('eta_dynamic') is not None) is True, sorted(s.keys())
        finally:
            __import__('shutil').rmtree(_hwork, ignore_errors=True)
