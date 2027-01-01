"""SEE-1667 §SPEC-007（B-BUG-013）：risk 地图宇宙外目标具名失败。

crap.md 语义：`target_not_in_map_universe` + 重建指引，先于任何 GUT
（不烧插桩臂）；越界文件不进 warm-up、零 GUT 腿。修前经
CoverageMappingError → run_error → tool_chain_gap 静默 ok=true（B-056）。
--skip-measure 与 mode=off 不走预检；宇宙内目标照常进入 warm-up 与
车道（对照 B-052b 形态不变）。地图读取经契约视图（SEE-1654 S6）——
测试以 stub 视图注入绑定面，不依赖新鲜度机制（进程级全局态敏感）。
"""


from __future__ import annotations

import json

from godot_qa_toolkit.cli import main as cli_main
from godot_qa_toolkit import cli_measure_risk


class _StubMapView:
    def __init__(self, doc):
        self.doc = doc


def _stub_view(monkeypatch, bound=("src/a.gd",)):
    """绑定面 stub（B07a 适配：map_read.view 切源为账本统一接口后，
    stub `ledger_entry.freshness_state`（fresh）与 `target_universe`
    （bound）注入绑定面，其余走 gd_universe 回退路径不变）。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    monkeypatch.setattr(
        le, "freshness_state",
        lambda root: {"present": True, "fresh": True})
    monkeypatch.setattr(le, "target_universe", lambda root: list(bound))


def _fixture(tmp_path, monkeypatch):
    """生产宇宙按规则含 src/ 全目录；绑定面 stub 只绑 src/a.gd。测量链
    boom——预检必须在任何 GUT/车道之前拦下。"""
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    # SEE-1769 §SPEC-011：默认 --core-tests 路径是生效测量面的必备夹具
    (root / "tests" / "unit").mkdir(parents=True)
    for name in ("a.gd", "other.gd"):
        (root / "src" / name).write_text("extends RefCounted\n",
                                         encoding="utf-8")
    _stub_view(monkeypatch)

    def _boom(*_a, **_k):
        raise AssertionError("lanes/warm-up must not run after the "
                             "universe precheck")

    monkeypatch.setattr("godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
                        _boom)
    return root


def test_outside_universe_named_failure_before_any_gut(tmp_path, monkeypatch,
                                                       capsys):
    root = _fixture(tmp_path, monkeypatch)
    rc = cli_main(["measure", "risk", "src/other.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["ok"] is False
    assert doc["summary"]["reason"] == "target_not_in_map_universe"
    assert doc["summary"]["targets_outside_universe"] == ["src/other.gd"]
    assert "map-update" in doc["summary"]["suggested_action"]
    assert not (tmp_path / "r.json").exists(), "no report before lanes"
    assert "target_not_in_map_universe" in captured.err, \
        "stderr must disclose"


def test_virgin_no_map_uses_scope_universe(tmp_path, monkeypatch, capsys):
    root = tmp_path / "proj2"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.gd").write_text("extends RefCounted\n",
                                       encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_x.gd").write_text("extends GutTest\n",
                                              encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps(
        {"production": {"include": [{"kind": "dir", "value": "src"}]}}),
        encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")

    def _boom(*_a, **_k):
        raise AssertionError("map build must not start for an "
                             "out-of-universe target")

    monkeypatch.setattr("godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
                        _boom)
    rc = cli_main(["measure", "risk", "tests/test_x.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["reason"] == "target_not_in_map_universe"


def test_in_universe_target_passes_precheck(tmp_path, monkeypatch, capsys):
    root = _fixture(tmp_path, monkeypatch)
    warmed = []
    monkeypatch.setattr(
        "godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
        lambda *a, **k: warmed.append(a))
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "src/a.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
    assert warmed, "in-universe target must reach the warm-up"


def test_skip_measure_bypasses_precheck(tmp_path, monkeypatch, capsys):
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "src/other.gd",
                   "--project-root", str(root), "--skip-measure",
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
    assert (tmp_path / "r.json").is_file()


def test_multi_target_partial_outside_lists_all_and_fails_before_gut(
        tmp_path, monkeypatch, capsys):
    """多目标部分越界：整条命令在起 GUT 前具名失败，并列出全部越界文件
    （B-BUG-013 补充判据）；非生产目标的重建指引直说重建无用。"""
    root = _fixture(tmp_path, monkeypatch)
    rc = cli_main(["measure", "risk", "src/a.gd", "src/other.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["summary"]["reason"] == "target_not_in_map_universe"
    assert doc["summary"]["targets_outside_universe"] == ["src/other.gd"]
    assert not (tmp_path / "r.json").exists()
    assert "target_not_in_map_universe" in captured.err


def test_non_production_targets_guidance_says_rebuild_useless(
        tmp_path, monkeypatch, capsys):
    root = tmp_path / "proj3"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.gd").write_text("extends RefCounted\n",
                                       encoding="utf-8")
    (root / "tests").mkdir()
    for name in ("test_x.gd", "test_y.gd"):
        (root / "tests" / name).write_text("extends GutTest\n",
                                           encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps(
        {"production": {"include": [{"kind": "dir", "value": "src"}]}}),
        encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setattr("godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
                        lambda *a, **k: None)
    rc = cli_main(["measure", "risk", "tests/test_x.gd", "tests/test_y.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["reason"] == "target_not_in_map_universe"
    assert doc["summary"]["targets_non_production"] == [
        "tests/test_x.gd", "tests/test_y.gd"]
    # 复核第二批顺手项：全部越界都是非生产 → suggested_action 不再以
    # rebuild 开头/提及重建（按构造无用），直说传生产 .gd 目标
    sa = doc["summary"]["suggested_action"]
    assert "rebuild" not in sa, sa
    assert "non-production files" in sa
    assert "pass production .gd targets" in sa


def test_mode_off_bypasses_precheck(tmp_path, monkeypatch, capsys):
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "off")
    monkeypatch.setattr("godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
                        lambda *a, **k: None)
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "src/other.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
