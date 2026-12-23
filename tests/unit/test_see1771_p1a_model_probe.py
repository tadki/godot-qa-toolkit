"""SEE-1771 §SPEC-005 P1a：coverage 低层类型/常量/sink 归位的身份钉。

- 常量唯一来源 `coverage/probe.py`（runner/instrument/backup 三方同一
  对象，无第二字面量）；
- 类型唯一来源 `coverage/model.py`（runner re-export 与 instrument 直取
  同一对象；runner 的旧本地定义已删除，不再遮蔽 registry.lines 导入）；
- sink 解析唯一实现 `coverage/evidence.py`（runner re-export 供读端
  自用；evidence 内部路径走本地绑定）；
- 回指边消失：instrument 不再 import runner，evidence 不再 import
  runner（P1a 处置 #22/#23/#47）。
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.coverage.evidence as evidence_mod
import godot_qa_toolkit.coverage.instrument as instrument_mod
import godot_qa_toolkit.coverage.runner as runner_mod
from godot_qa_toolkit.coverage import model as model_mod
from godot_qa_toolkit.coverage import probe as probe_mod
from godot_qa_toolkit.measurement import backup as backup_mod


def test_probe_constants_single_source():
    """常量身份钉：runner/instrument/backup 三方都是 probe 叶同一对象。"""
    assert runner_mod.PROBE_PREFIX is probe_mod.PROBE_PREFIX
    assert instrument_mod.PROBE_PREFIX is probe_mod.PROBE_PREFIX
    assert backup_mod.PROBE_RESIDUE_MARK is probe_mod.PROBE_PREFIX
    assert instrument_mod._SINK_DIR_MARKER is probe_mod._SINK_DIR_MARKER
    assert probe_mod.PROBE_PREFIX == "__qa_cov_probe_"


def test_model_types_single_source():
    """类型身份钉：runner re-export 与 instrument 直取都是 model 叶同一
    对象；runner 源码不再含本地 class 定义（旧遮蔽实现已删）。"""
    assert runner_mod.ExecutableLine is model_mod.ExecutableLine
    assert runner_mod.BranchSet is model_mod.BranchSet
    assert runner_mod.BranchItem is model_mod.BranchItem
    assert instrument_mod.ExecutableLine is model_mod.ExecutableLine
    assert instrument_mod.BranchSet is model_mod.BranchSet
    src = inspect.getsource(runner_mod)
    assert "class ExecutableLine" not in src, "runner 残留第二类型实现"


def test_sink_resolution_single_implementation():
    """sink 解析唯一实现在 evidence：runner 只 re-export（读端自用），
    evidence 内部走本地绑定；两处函数同一对象。"""
    assert (runner_mod._resolve_user_sink
            is evidence_mod._resolve_user_sink)
    assert (runner_mod._resolve_user_sink_dir
            is evidence_mod._resolve_user_sink_dir)
    ev_src = inspect.getsource(evidence_mod)
    assert "from .runner import _resolve_user_sink" not in ev_src, \
        "evidence 残留对 runner 的回指导入"


def test_back_edges_to_runner_removed():
    """P1a 声明移除的回指边必须消失：instrument/evidence 的源码不再
    import coverage.runner（D4 图上对应处置 #22/#23 的两条回指边）。"""
    assert "coverage.runner" not in inspect.getsource(instrument_mod)
    assert "coverage.runner" not in inspect.getsource(evidence_mod)
    assert "from ..coverage.runner" not in inspect.getsource(backup_mod)
