"""SEE-1805 §SPEC-009：隔离执行——固定槽复用目录只同步变更（M-1
manifest 契约）、独立 HOME/TMPDIR、沿用 GlobalGodotGate 并发闸（D12）、
源树零改动、_run_shard_leg 复用同槽；增量腿隔离与 BareNameFakeGodot
端到端钉的冲突部分见交付汇报（待裁定，当前腿保持源树 in-place +
恢复走廊）。

零真 Godot：引擎拉起一律公开 `shadowio.spawn_godot` 桩。"""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import engine
from godot_qa_toolkit.gutexec import exec_slot
from godot_qa_toolkit.measurement import arms
from godot_qa_toolkit.measurement import increment_runner
from godot_qa_toolkit.measurement import shadowio

from tests.unit.attribution_fixtures import install_recipe


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    return proj


def _tree_sha(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and ".qa-cache" not in p.relative_to(root).parts:
            h.update(str(p.relative_to(root)).encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


# ───────────────── 增量同步 ─────────────────


def test_second_sync_skips_all_and_inodes_stable(tmp_path):
    """二次同步 copied==0、skipped==全部、文件 inode 不变（M-1：manifest
    stat 跳过、复用固定目录、不逐文件重算 sha）。"""
    proj = _proj(tmp_path)
    with exec_slot.acquire_exec_slot(str(proj), group="sync") as slot:
        d1 = exec_slot.sync_slot_tree(proj, slot.root)
        assert d1["copied"] >= 3, d1
        target = slot.root / "prod.gd"
        ino1 = target.stat().st_ino
        d2 = exec_slot.sync_slot_tree(proj, slot.root)
        assert d2["copied"] == 0, d2
        assert d2["removed"] == 0, d2
        assert d2["skipped"] >= d1["copied"], d2
        assert target.stat().st_ino == ino1


def test_sync_change_copies_delete_removes(tmp_path):
    """改 1 拷 1；删 1 删 1（M-1：manifest 有而源已删 → removed，槽内
    不残留源树已删文件）。"""
    proj = _proj(tmp_path)
    with exec_slot.acquire_exec_slot(str(proj), group="sync") as slot:
        exec_slot.sync_slot_tree(proj, slot.root)
        (proj / "prod.gd").write_text("extends Node\n# drift\n",
                                      encoding="utf-8")
        d = exec_slot.sync_slot_tree(proj, slot.root)
        assert d["copied"] == 1 and d["removed"] == 0, d
        (proj / "tests" / "unit" / "test_a.gd").unlink()
        d = exec_slot.sync_slot_tree(proj, slot.root)
        assert d["removed"] == 1 and d["copied"] == 0, d
        assert not (slot.root / "tests" / "unit" / "test_a.gd").exists()


def test_sync_skips_slot_generated_and_excluded(tmp_path):
    """M-1：槽内引擎自生文件（非 manifest）永不清除；.qa-cache/.git 与
    SLOT_MARK 不进同步面。"""
    proj = _proj(tmp_path)
    (proj / ".git").mkdir(exist_ok=True)
    (proj / ".git" / "HEAD").write_text("ref: x\n", encoding="utf-8")
    with exec_slot.acquire_exec_slot(str(proj), group="sync") as slot:
        exec_slot.sync_slot_tree(proj, slot.root)
        (slot.root / ".godot").mkdir(exist_ok=True)
        (slot.root / ".godot" / "engine-generated.cache").write_text(
            "x\n", encoding="utf-8")
        (proj / "prod.gd").write_text("extends Node\n# drift\n",
                                      encoding="utf-8")
        d = exec_slot.sync_slot_tree(proj, slot.root)
        assert d["copied"] == 1, d
        assert (slot.root / ".godot" / "engine-generated.cache").exists(), \
            "槽内自生文件不清除"
        assert not (slot.root / ".git" / "HEAD").exists(), ".git 不同步"
        assert not (slot.root / ".qa-cache" / "attribution-map.json").exists()


def test_sync_symlink_becomes_regular_file(tmp_path):
    """源树 symlink 在槽内解引用为普通文件（不硬链、零写穿）。"""
    proj = _proj(tmp_path)
    real = proj / "prod.gd"
    link = proj / "tests" / "unit" / "link.gd"
    link.symlink_to(real)
    with exec_slot.acquire_exec_slot(str(proj), group="sync") as slot:
        d = exec_slot.sync_slot_tree(proj, slot.root)
        assert d["symlinks_dereferenced"] >= 1, d
        target = slot.root / "tests" / "unit" / "link.gd"
        assert target.is_file() and not target.is_symlink()
        assert target.read_text(encoding="utf-8") == \
            real.read_text(encoding="utf-8")
        assert not target.samefile(real), "槽内必须自有 inode"


# ───────────────── 槽租约与环境隔离 ─────────────────


def test_slot_env_home_tmpdir_distinct_and_non_host(tmp_path):
    """槽间 HOME/TMPDIR 互异且非宿主值，全部落在槽目录内。"""
    proj = _proj(tmp_path)
    host_home = os.environ.get("HOME", "")
    envs = []
    with exec_slot.acquire_exec_slot(str(proj), group="env") as s1:
        with exec_slot.acquire_exec_slot(str(proj), group="env") as s2:
            envs.append(exec_slot.slot_env(s1.root))
            envs.append(exec_slot.slot_env(s2.root))
            assert envs[0]["HOME"] != envs[1]["HOME"]
            assert envs[0]["TMPDIR"] != envs[1]["TMPDIR"]
    for env in envs:
        assert env["HOME"] != host_home
        assert env["TMPDIR"] != os.environ.get("TMPDIR", "")
        assert str(proj) in env["HOME"], "隔离目录锚项目槽内"


def test_pool_size_follows_gate_env(tmp_path, monkeypatch):
    """pool_size 默认 max(1, engine.slot_capacity())，随
    GQT_GLOBAL_GODOT_SLOTS 生效。"""
    proj = _proj(tmp_path)
    monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "2")
    assert exec_slot.pool_size(str(proj)) == 2
    assert engine.slot_capacity() == 2


def test_slot_lease_exclusive_and_timeout(tmp_path, monkeypatch):
    """单槽 flock 租约：并发获取拿不同槽；租约耗尽时具名超时。"""
    proj = _proj(tmp_path)
    monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "1")
    with exec_slot.acquire_exec_slot(str(proj), group="gate",
                                     wait_timeout_s=0.5) as s1:
        assert (s1.root / exec_slot.SLOT_MARK).is_file()
        with pytest.raises(engine.GateWaitTimeoutError):
            with exec_slot.acquire_exec_slot(str(proj), group="gate",
                                             wait_timeout_s=0.2):
                pass


def test_gate_spawn_peak_capped_under_slots_env(tmp_path, monkeypatch):
    """GQT_GLOBAL_GODOT_SLOTS=2：真 GlobalGodotGate + 公开
    engine.spawn_godot 桩，4 worker 并发峰值 ≤2。"""
    proj = _proj(tmp_path)
    monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "2")
    lock = __import__("threading").Lock()
    peak = {"cur": 0, "max": 0}

    def _spawn(argv, **kwargs):
        with lock:
            peak["cur"] += 1
            peak["max"] = max(peak["max"], peak["cur"])
        time.sleep(0.03)
        with lock:
            peak["cur"] -= 1
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(engine, "spawn_godot", _spawn)

    def _worker(i: int) -> None:
        with exec_slot.acquire_exec_slot(str(proj), group="peak",
                                         wait_timeout_s=30) as slot:
            with engine.GlobalGodotGate(str(proj), wait_timeout_s=30):
                engine.spawn_godot(["godot", "--version"], cwd=str(proj))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_worker, range(4)))
    assert 1 <= peak["max"] <= 2, peak


# ───────────────── 分片腿接线：同槽复用 + 源树零改动 ─────────────────
# 经公开 run_arm 驱动（E4a：新测试零私有引用）；引擎拉起一律公开
# spawn_godot 桩（shadowio 再导出名）。


def _leg_proj(tmp_path: Path) -> Path:
    proj = _proj(tmp_path)
    (proj / "tests" / "unit" / "helper_0.gd").write_text(
        "extends Node\n", encoding="utf-8")
    (proj / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    gut = proj / "addons" / "gut" / "gut_cmdln.gd"
    gut.parent.mkdir(parents=True, exist_ok=True)
    gut.write_text("extends SceneTree\n", encoding="utf-8")
    return proj


def _stub_leg(tmp_path, monkeypatch):
    seen = []
    proj_holder: list = []

    def _fake_spawn(argv, capture_output=False, text=False, timeout=None,
                    cwd=None, env=None):
        # MEDIUM-2 判别力：拉起引擎那一刻读取执行根（--path 指向的槽）
        # 下的目标文件与钩子，并同刻读取源树文件——「同一时刻」取证
        cwd = Path(cwd) if cwd else Path.cwd()
        target = cwd / "prod.gd"
        hook = cwd / "addons" / "gqt_cov_pre_hook.gd"
        src_target = (proj_holder[0] / "prod.gd") if proj_holder else None
        seen.append({"cwd": str(cwd),
                     "home": (env or {}).get("HOME", ""),
                     "tmp": (env or {}).get("TMPDIR", ""),
                     "xdg": (env or {}).get("XDG_DATA_HOME", ""),
                     "slot_prod": (target.read_text(encoding="utf-8")
                                   if target.is_file() else None),
                     "slot_hook": (hook.read_text(encoding="utf-8")
                                   if hook.is_file() else None),
                     "src_prod_now": (src_target.read_text(encoding="utf-8")
                                      if src_target and
                                      src_target.is_file() else None)})
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(shadowio, "spawn_godot", _fake_spawn)
    return seen, proj_holder


INSTR_MARK = "// __GQT_INSTR_MARK__"


def _leg_prepared(proj: Path) -> dict:
    """MEDIUM-2 判别力：插桩模板带标记（与源文件不同）且含 sink uuid
    占位符（臂装载要求）——执行根内文件是否为插桩文本因此可判别。"""
    from godot_qa_toolkit.registry.functions import build_file_registry
    from godot_qa_toolkit.registry.manifest import build_probe_manifest_v2
    from godot_qa_toolkit.measurement import prepcache

    prod = proj / "prod.gd"
    src = prod.read_text(encoding="utf-8")
    template = (src + "\n" + INSTR_MARK + "\n"
                + prepcache.SINK_UUID_PLACEHOLDER + "\n")
    registry = build_file_registry(src, file_label="prod.gd")
    manifest = build_probe_manifest_v2(src, registry)
    return {"prod.gd": {
        "abs": str(prod), "src": src, "template": template,
        "template_attr": template, "probe_lines": [2],
        "block_map": {2: [2]},
        "probe_manifest": manifest, "registry": registry}}


def _tree_sha_ex(root: Path) -> str:
    """源树 sha（排除 .qa-cache/.dev 工具目录——源代码与测试面零改动
    的断言口径）。"""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in (".qa-cache", ".dev") for part in rel.parts):
            continue
        h.update(str(rel).encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()


def test_run_arm_leg_reuses_slot_source_untouched(tmp_path, monkeypatch):
    """腿级隔离（公开 run_arm 驱动）：连续两腿复用同槽（固定目录 +
    SLOT_MARK manifest）、独立 HOME/TMPDIR 非宿主锚槽内、gate 锚真实
    项目根、源树零改动（shadow_instrument 两形态）。"""
    proj = _leg_proj(tmp_path)
    seen, proj_holder = _stub_leg(tmp_path, monkeypatch)
    proj_holder.append(proj)
    sha0 = _tree_sha_ex(proj)
    recipe = {"gut_face": {"dirs": ["res://tests/unit"]}}
    prepared = _leg_prepared(proj)
    instr_mark = INSTR_MARK
    form_cwds: list = []
    form_seen: list = []
    for shadow_instrument in (False, True):
        seen.clear()
        arms.run_arm(
            "gut_full", root=proj, prepared=dict(prepared), recipe=recipe,
            test_attribution=True, attribution_causal=False,
            shadow_instrument=shadow_instrument, shard_width=1,
            timeout_s=10)
        # MEDIUM-2 判别力：执行根（槽）下目标文件在该形态执行那一刻的
        # 内容断言；「同一时刻」源树文件对照
        assert seen, "该形态应有引擎拉起"
        form_cwds.append(seen[0]["cwd"])
        form_seen.append(list(seen))
        for s in seen:
            assert s["slot_prod"] is not None, "执行根下有目标文件"
            if shadow_instrument:
                assert instr_mark in s["slot_prod"], \
                    "shadow=True：执行根文件为插桩文本（槽内直写）"
                assert s["src_prod_now"] == "extends Node\n", \
                    "同一时刻：True 形态拉起时源树仍是原文"
            else:
                # 非 shadow 形态既有行为：源树注入 + sync 中转，执行根
                # 与此刻源树文件一致（同为一轮注入的插桩文本）
                assert s["slot_prod"] == s["src_prod_now"], \
                    "shadow=False：执行根文件与此刻源文件一致"
        assert (proj / "prod.gd").read_text(encoding="utf-8") == \
            "extends Node\n", "该形态下源树恢复原文"
    # 环境隔离断言（§SPEC-009；db677578 版恢复——两形态全部拉起合并断言）
    all_seen = [s for form in form_seen for s in form]
    assert len(all_seen) >= 2, all_seen
    for s in all_seen:
        assert s["home"] and s["home"] != os.environ.get("HOME", "")
        assert s["tmp"] and s["tmp"] != os.environ.get("TMPDIR", "")
        assert Path(s["cwd"]) != proj, "运行根是槽副本而非源树"
        assert str(Path(s["cwd"])).startswith(
            str(proj / ".qa-cache")), "HOME 锚槽内"
    # 环境隔离断言（§SPEC-009；db677578 版恢复——两形态全部拉起合并断言）
    assert len(all_seen) >= 2, all_seen
    for s in all_seen:
        assert s["home"] and s["home"] != os.environ.get("HOME", "")
        assert s["tmp"] and s["tmp"] != os.environ.get("TMPDIR", "")
        assert Path(s["cwd"]) != proj, "运行根是槽副本而非源树"
        assert str(Path(s["cwd"])).startswith(
            str(proj / ".qa-cache")), "HOME 锚槽内"
    sha1 = _tree_sha_ex(proj)
    assert sha0 == sha1, "源树零改动（槽化后源树不再被腿触碰）"
    assert form_cwds[0] == form_cwds[-1], "两形态复用同槽（固定目录）"
    slot_root = Path(form_cwds[-1])
    assert slot_root != proj, "运行根是槽副本而非源树"
    assert (slot_root / exec_slot.SLOT_MARK).is_file()
    assert (proj / ".qa-cache" / "gqt-godot-slots").is_dir(), \
        "gate 锚真实项目根（跨进程闸槽目录在真实根下）"
    assert (proj / "prod.gd").read_text(encoding="utf-8") == \
        "extends Node\n", "源树生产文件未被插桩触碰"


def test_increment_gut_leg_runs_in_slot_source_untouched(tmp_path,
                                                         monkeypatch):
    """H-5 必补（GUT 腿）：增量 GUT 腿在隔离槽内跑（spawn cwd = 槽根、
    SLOT_MARK 在场），独立 HOME/TMPDIR 非宿主、gate 锚真实根、跑后源
    树逐字节原文、零钩子残留（公开 spawn_godot 桩）。"""
    import shutil as _shutil

    proj = _leg_proj(tmp_path)
    target = proj / "prod.gd"
    original = target.read_text(encoding="utf-8")
    sha0 = _tree_sha_ex(proj)
    seen: list = []

    def _fake_spawn(argv, capture_output=False, text=False, timeout=None,
                    cwd=None, env=None):
        # MEDIUM-2 判别力：拉起引擎那一刻读取执行根（--path 指向的槽）
        # 下的目标文件与钩子，并同刻读取源树文件——「同一时刻」取证
        exec_root = Path(cwd) if cwd else Path.cwd()
        target_in_slot = exec_root / "prod.gd"
        hook_in_slot = exec_root / "addons" / "gqt_cov_pre_hook.gd"
        seen.append({"cwd": str(exec_root),
                     "home": (env or {}).get("HOME", ""),
                     "tmp": (env or {}).get("TMPDIR", ""),
                     "slot_prod": (target_in_slot.read_text(encoding="utf-8")
                                   if target_in_slot.is_file() else None),
                     "slot_hook": (hook_in_slot.read_text(encoding="utf-8")
                                   if hook_in_slot.is_file() else None),
                     "src_prod_now": target.read_text(encoding="utf-8")})
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(shadowio, "spawn_godot", _fake_spawn)
    instrumented = original.replace("\n", "\n// __GQT_INSTR__\n", 1)
    templates = {"prod.gd": {
        "abs": str(target), "src": original,
        "template": instrumented}}
    results, xdg = increment_runner.execute_rerun_scripts(
        proj, ["res://tests/unit"], ["test_a.gd"], 10, templates,
        False, "uuid-h5-leg")
    assert results and results[0]["rc"] == 0, results
    assert len(seen) == 1, seen
    slot_root = Path(seen[0]["cwd"])
    assert seen[0]["cwd"] != str(proj), "运行根是槽副本而非源树"
    assert (slot_root / exec_slot.SLOT_MARK).is_file()
    # MEDIUM-2 判别力：执行那一刻槽内目标文件正是插桩模板、钩子在槽内；
    # 同一时刻源树仍是原文
    assert seen[0]["slot_prod"] == instrumented, \
        "GUT 腿：执行根 prod.gd 为插桩文本"
    assert seen[0]["slot_hook"] is not None and \
        "qa-cov-attr-tests-" in seen[0]["slot_hook"], \
        "GUT 腿：ATTR 钩子在槽内"
    assert seen[0]["src_prod_now"] == original, \
        "同一时刻：拉起时源树文件仍是原文"
    assert seen[0]["home"] and seen[0]["home"] != os.environ.get("HOME", "")
    assert seen[0]["tmp"] and seen[0]["tmp"] != os.environ.get("TMPDIR", "")
    assert (proj / ".qa-cache" / "gqt-godot-slots").is_dir(), \
        "gate 锚真实项目根"
    assert _tree_sha_ex(proj) == sha0, "源树零改动（H-5）"
    assert not (proj / "addons" / "gqt_cov_pre_hook.gd").exists()
    for x in xdg:
        _shutil.rmtree(x, ignore_errors=True)


def test_gherkin_increment_leg_runs_in_slot_source_untouched(
        tmp_path, monkeypatch):
    """H-5 必补（Gherkin 腿）：增量 Gherkin 腿在隔离槽内跑（spawn cwd =
    槽根、SLOT_MARK 在场），跑后源树 sha 不变（gherkin 管线经公开名桩
    短路编译/校验，零真 Godot）。"""
    import shutil as _shutil

    from godot_qa_toolkit.gherkin import addon as _gh_addon
    from godot_qa_toolkit.gherkin import run as _gh_run
    from godot_qa_toolkit.gherkin import suite as _gh_suite

    proj = _leg_proj(tmp_path)
    target = proj / "prod.gd"
    original = target.read_text(encoding="utf-8")
    sha0 = _tree_sha_ex(proj)
    seen: list = []

    def _fake_spawn(argv, capture_output=False, text=False, timeout=None,
                    cwd=None, env=None):
        # MEDIUM-2 判别力：拉起引擎那一刻读取执行根（--path 指向的槽）
        # 下的目标文件与钩子，并同刻读取源树文件——「同一时刻」取证
        exec_root = Path(cwd) if cwd else Path.cwd()
        target_in_slot = exec_root / "prod.gd"
        hook_in_slot = exec_root / "addons" / "gqt_cov_pre_hook.gd"
        seen.append({"cwd": str(exec_root),
                     "slot_prod": (target_in_slot.read_text(encoding="utf-8")
                                   if target_in_slot.is_file() else None),
                     "slot_hook": (hook_in_slot.read_text(encoding="utf-8")
                                   if hook_in_slot.is_file() else None),
                     "src_prod_now": target.read_text(encoding="utf-8")})
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(shadowio, "spawn_godot", _fake_spawn)
    fake_suite = proj / ".gqt-suite-fake"
    monkeypatch.setattr(_gh_addon, "compile_preflight",
                        lambda root, **k: None)
    monkeypatch.setattr(_gh_addon, "run_validator_preflight",
                        lambda root, **k: None)
    monkeypatch.setattr(_gh_suite, "create_suite_dir",
                        lambda root, **k: fake_suite)
    monkeypatch.setattr(_gh_suite, "compile_keys_to_suite",
                        lambda root, keys, sd: {"manifests": {}})
    monkeypatch.setattr(_gh_run, "replay_check",
                        lambda root, key, **k: None)
    instrumented = original.replace("\n", "\n// __GQT_INSTR__\n", 1)
    templates = {"prod.gd": {
        "abs": str(target), "src": original, "template": instrumented,
        "probe_lines": [], "block_map": {}, "registry": None}}
    fresh, executions, _cmp = increment_runner.run_gherkin_increment_leg(
        proj, ["demo"], templates, {"recipe_hash": "x"}, False,
        "uuid-h5-gh", 10)
    assert executions, executions
    assert len(seen) == 1, seen
    slot_root = Path(seen[0]["cwd"])
    assert seen[0]["cwd"] != str(proj), "运行根是槽副本而非源树"
    assert (slot_root / exec_slot.SLOT_MARK).is_file()
    # MEDIUM-2 判别力：执行那一刻槽内目标文件正是插桩模板、钩子在槽内
    assert seen[0]["slot_prod"] == instrumented, \
        "Gherkin 腿：执行根 prod.gd 为插桩文本"
    assert seen[0]["slot_hook"] is not None and \
        "qa-cov-attr-tests-" in seen[0]["slot_hook"], \
        "Gherkin 腿：ATTR 钩子在槽内"
    assert seen[0]["src_prod_now"] == original, \
        "同一时刻：拉起时源树文件仍是原文"
    assert _tree_sha_ex(proj) == sha0, "源树零改动（H-5）"
    _shutil.rmtree(fake_suite, ignore_errors=True)
