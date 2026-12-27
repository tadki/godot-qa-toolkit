"""§SPEC-058（SEE-1659）：测试地图写入路径补 `.qa-cache/.gitignore`。

判据（SEE-1659 description Spec 表 §SPEC-058，Owner 2026-11-30 裁定
「加 gitignore」）：
- 第一次写地图之后 `.qa-cache/.gitignore` 存在且内容为 `*`，项目
  `git status` 不显示 `.qa-cache/`；
- 该文件已存在时不改写；
- 写不出（如目录不可写）不影响地图写入，零新增失败面。

语义边界（决策 9/24，卫生项）：与 `shadow.ensure_qa_cache_ignored`
的「写失败 fail-loud、内容不符即覆写」是有意不同的语义——地图路径
不改写既有文件、吞 OSError。夹具沿用 `map_contract_fixtures`（决策
19：身份/指纹一律由真实产物派生）；建图管线 `_ensure_generate` 打桩
写 `_fresh_doc`，落盘/装填/校验链全真，无需真 Godot。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb

import json
import os
import subprocess
from pathlib import Path

from tests.unit.map_contract_fixtures import (
    _fresh_doc,
    _make_project,
    _write_map,
)


def _git_sandbox_env() -> dict:
    """git 判定与全局配置解耦（global/system excludesFile 等不得替
    本测制造「恰好干净」的假绿）。"""
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_SYSTEM"] = "/dev/null"
    return env


def _git_init(proj: Path) -> None:
    subprocess.run(["git", "init", "-q", str(proj)], check=True,
                   capture_output=True, timeout=30, env=_git_sandbox_env())


def _porcelain(proj: Path) -> list[str]:
    r = subprocess.run(
        ["git", "-C", str(proj), "status", "--porcelain"],
        check=True, capture_output=True, text=True, timeout=30,
        env=_git_sandbox_env())
    return r.stdout.splitlines()


def _create_map_via_refresh(proj: Path, monkeypatch) -> dict:
    """无地图项目走契约 `refresh` 创建腿：`_ensure_generate` 打桩写
    `_fresh_doc`（决策 19 形态），mkdir/装填/装填后校验全真。"""
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    doc = _fresh_doc(proj)

    def fake_generate(root, out, *a, **k):
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return str(p)

    import godot_qa_toolkit.mutation.truth_select as ts

    monkeypatch.setattr(amb, "_ensure_generate", fake_generate)
    from godot_qa_toolkit.attrmap.map_contract import refresh

    outcome = refresh(str(proj), [])
    assert outcome.get("fresh") is True, outcome
    return outcome


def test_spec058_first_map_write_creates_self_ignore(tmp_path, monkeypatch):
    """判据 1：第一次写地图之后 `.qa-cache/.gitignore` 存在且内容为
    `*`，项目 `git status` 不显示 `.qa-cache/`。"""
    proj = _make_project(tmp_path)
    _git_init(proj)
    _create_map_via_refresh(proj, monkeypatch)
    gi = proj / ".qa-cache" / ".gitignore"
    assert gi.is_file(), "第一次写地图后必须补自含忽略文件"
    assert gi.read_text(encoding="utf-8").strip() == "*"
    lines = _porcelain(proj)
    qa = [ln for ln in lines if ".qa-cache" in ln]
    assert qa == [], f"git status 不得显示 .qa-cache/: {qa}"
    # porcelain 通道自检：项目确有其他未跟踪文件，排除「恰好干净」假绿
    assert any(not ln.endswith(".qa-cache/") for ln in lines), lines


def test_spec058_existing_gitignore_left_untouched(tmp_path, monkeypatch):
    """判据 2：该文件已存在时不改写（既有内容不是 `*` 也原样保留——
    与 shadow 的覆写语义有意不同）。"""
    proj = _make_project(tmp_path)
    cache = proj / ".qa-cache"
    cache.mkdir(parents=True)
    (cache / ".gitignore").write_text("!.keep\n", encoding="utf-8")
    _create_map_via_refresh(proj, monkeypatch)
    assert (cache / "attribution-map.json").is_file(), "地图必须已写入"
    assert (cache / ".gitignore").read_text(
        encoding="utf-8") == "!.keep\n", "已存在的忽略文件不得改写"


def test_spec058_gitignore_write_failure_keeps_map_write(
        tmp_path, monkeypatch):
    """判据 3：忽略文件写不出 → 地图照常写入、零新增失败面（fail-loud
    实现会让 refresh 以 MapContractError 出口，本测即红）。"""
    proj = _make_project(tmp_path)
    orig_write_text = Path.write_text

    def deny_gitignore_write(self, *a, **k):
        if self.name == ".gitignore":
            raise OSError(13, "permission denied (probe)")
        return orig_write_text(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", deny_gitignore_write)
    _create_map_via_refresh(proj, monkeypatch)
    map_file = proj / ".qa-cache" / "attribution-map.json"
    assert map_file.is_file(), "忽略文件写不出时地图必须照常写入"
    json.loads(map_file.read_text(encoding="utf-8"))


def test_spec058_increment_map_write_creates_self_ignore(
        tmp_path, monkeypatch):
    """判据 1（增量腿）：既有地图经增量续新落盘后同样补自含忽略文件
    （旧版 gqt 建的图没有该文件时，map-update 增量补齐）。"""
    proj = _make_project(tmp_path)
    _write_map(proj, _fresh_doc(proj))
    # 改动生产文件 → 地图不新鲜 → 契约 refresh 走增量腿
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f(a):\n\treturn a\n", encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    from godot_qa_toolkit.measurement import increment as inc_mod

    called: list = []

    def fake_increment(project_root, targets, recipe, path, changed, tmp,
                       *a, **k):
        called.append(list(changed))
        Path(tmp).write_text(
            json.dumps(_fresh_doc(proj), ensure_ascii=False),
            encoding="utf-8")
        return {"mode": "increment"}

    monkeypatch.setattr(inc_mod, "run_attribution_increment", fake_increment)

    def no_full_fallback(*a, **k):
        raise AssertionError("本测夹具必须走增量腿而非具名全量回退")

    monkeypatch.setattr(inc_mod, "fallback_full_face", no_full_fallback)
    from godot_qa_toolkit.attrmap.map_contract import refresh

    outcome = refresh(str(proj), [])
    assert called, "本测必须经 run_attribution_increment 增量腿"
    assert outcome.get("fresh") is True, outcome
    gi = proj / ".qa-cache" / ".gitignore"
    assert gi.is_file(), "增量写地图后必须补自含忽略文件"
    assert gi.read_text(encoding="utf-8").strip() == "*"
