"""SEE-1771 §SPEC-005 P0：目标预检顺序对照钉（Atlas 复核 HIGH 项）。

钉住 P4a 改造前的既有行为基线——**缺失 / 不可读 / 已插桩 / 无可执行行**
四类目标都必须在 refresh 触达之前短路：

- `_cov_precheck`（coverage/runner.py）：缺失具名 FileNotFoundError、
  不可读/已插桩具名失败信封；
- `project_file_coverage`（coverage/mapping.py）：无可执行行 →
  `source="vacuous"` 直接返回，不进 `_mapping_ensure`。

对照断言：`GQT_ATTRIBUTION_MAP_MODE=auto` 下 `_mapping_ensure` 与
`map_contract.refresh` 零调用、零地图写入、返回形态稳定——证明任何
"先 refresh 再投影" 的 P4a 重组都不许改变这四类的顺序与退出语义。
"""
from __future__ import annotations

import json  # gazelle:include_dep //src/godot_qa_toolkit/mutation
from pathlib import Path

import pytest

P = "src/godot_qa_toolkit/"


@pytest.fixture
def proj(tmp_path, monkeypatch):
    """假项目 + auto 模式 + refresh/ensure 双计数探针。"""
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    counts = {"ensure": 0, "refresh": 0}

    def _ensure(*a, **k):
        counts["ensure"] += 1
        raise AssertionError("_mapping_ensure 不得在预检短路前被调用")

    def _refresh(*a, **k):
        counts["refresh"] += 1
        raise AssertionError("map_contract.refresh 不得被提前调用")

    import godot_qa_toolkit.coverage.mapping as mapping
    from godot_qa_toolkit.attrmap import map_contract

    monkeypatch.setattr(mapping, "_mapping_ensure", _ensure)
    monkeypatch.setattr(map_contract, "refresh", _refresh)
    return root, counts


def _assert_no_map_write(root):
    assert not (Path(root) / ".qa-cache" / "attribution-map.json").exists(), \
        "零地图写入被破坏"


# ─────────────── 1. 缺失目标 ───────────────

def test_missing_target_short_circuits_before_refresh(proj):
    root, counts = proj
    from godot_qa_toolkit.coverage.runner import run_coverage

    with pytest.raises(FileNotFoundError):
        run_coverage(str(root / "src" / "ghost.gd"), str(root), 80.0)
    assert counts == {"ensure": 0, "refresh": 0}
    _assert_no_map_write(root)


# ─────────────── 2. 不可读目标 ───────────────

def test_unreadable_target_named_failure_before_refresh(proj):
    root, counts = proj
    target = root / "src" / "opaque.gd"
    target.write_text("extends Object\n", encoding="utf-8")
    import os
    os.chmod(target, 0o000)
    try:
        from godot_qa_toolkit.coverage.runner import run_coverage

        out = run_coverage(str(target), str(root), 80.0)
    finally:
        os.chmod(target, 0o644)
    assert out.get("ok") is False or out.get("error"), out
    assert counts == {"ensure": 0, "refresh": 0}
    _assert_no_map_write(root)


# ─────────────── 3. 已插桩目标 ───────────────

def test_already_instrumented_target_named_failure_before_refresh(proj):
    root, counts = proj
    target = root / "src" / "dirty.gd"
    target.write_text(
        "extends Object\nfunc f():\n\t__qa_cov_probe_x()\n",
        encoding="utf-8")
    from godot_qa_toolkit.coverage.runner import run_coverage

    out = run_coverage(str(target), str(root), 80.0)
    text = json.dumps(out, ensure_ascii=False)
    assert "already instrumented" in text, text
    assert counts == {"ensure": 0, "refresh": 0}
    _assert_no_map_write(root)


# ─────────────── 4. 无可执行行（vacuous）───────────────

def test_no_executable_lines_vacuous_before_refresh(proj):
    root, counts = proj
    target = root / "src" / "comments_only.gd"
    target.write_text(
        "extends Object\n# 纯注释：无可执行行\nconst X := 1\n",
        encoding="utf-8")
    from godot_qa_toolkit.coverage.mapping import project_file_coverage
    from godot_qa_toolkit.coverage.runner import run_coverage

    m = project_file_coverage(str(root), str(target), None)
    assert m.get("source") == "vacuous", m
    assert not m.get("instrumentable_lines")
    r = run_coverage(str(target), str(root), 80.0)
    assert json.dumps(r, ensure_ascii=False).find("vacuous") >= 0, r
    assert counts == {"ensure": 0, "refresh": 0}
    _assert_no_map_write(root)
