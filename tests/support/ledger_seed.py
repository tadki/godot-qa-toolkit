"""SEE-1807 B03 选测单测共享种子夹具（公开名、纯账本、零引擎）。

用 `ledger_store`/`ledger_key` 公开接口在 `tmp_path` 合成账本，不生成也不读取
`attribution-map.json`；环境子键经 `toolchain_face.env_subkeys` 公开名打桩，不拉起 Godot。
"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit import map_facts, toolchain_face
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.digest import sha256_file


def fake_env_subkeys(root, arm, lane):
    common = {
        "godot": {"path": "godot-seed-stub", "version": "4.4", "sha256": "gsha"},
        "gqt_version": "seed-0",
        "autoloads": {},
    }
    if arm == "gherkin":
        return {"common": common, "gherkin": {
            "adapter_sha256": "a", "wiring_sha256": "w",
            "ops_version": "1", "excluded_feature_keys": []}}
    return {"common": common, "gut_full": {
        "gutconfig": {"dirs": ["res://tests/"], "include_subdirs": True,
                      "prefix": "test_", "excluded": []},
        "gut_plugin": {"version": "9.6", "sha256": "gut"}}}


def install_fake_env(monkeypatch) -> None:
    monkeypatch.setattr(toolchain_face, "env_subkeys", fake_env_subkeys)
    monkeypatch.delenv("GQT_MEASUREMENT_ACCEPTANCE_DISABLED", raising=False)


def write_rel(proj: Path, rel: str, text: str) -> None:
    p = Path(proj) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def gut_src(names, preloads=()) -> str:
    lines = ["extends GutTest"]
    for i, p in enumerate(preloads):
        lines.append(f'const P{i} = preload("res://{p}")')
    for n in names:
        lines.extend([f"func {n}() -> void:", "\tpass"])
    return "\n".join(lines) + "\n"


def node_src(preloads=(), extra: str = "") -> str:
    lines = ["extends Node"]
    for i, p in enumerate(preloads):
        lines.append(f'const P{i} = preload("res://{p}")')
    lines.extend(["func f() -> void:", "\tpass"])
    text = "\n".join(lines) + "\n"
    return text + extra if extra else text


def tscn_src(script_rels, extra_ext=()) -> str:
    lines = ["[gd_scene format=3]", ""]
    for i, rel in enumerate(script_rels):
        lines.append(f'[ext_resource type="Script" path="res://{rel}" id="{i + 1}"]')
    for j, rel in enumerate(extra_ext):
        lines.append(f'[ext_resource type="Resource" path="res://{rel}" id="r{j}"]')
    lines.append("")
    lines.append('[node name="Root" type="Node"]')
    return "\n".join(lines) + "\n"


def make_project(tmp_path: Path, name: str = "proj", *, files=None,
                 features=("demo",)) -> Path:
    proj = Path(tmp_path) / name
    proj.mkdir(parents=True, exist_ok=True)
    write_rel(proj, "project.godot", "config_version=5\n")
    write_rel(proj, ".gutconfig.json", json.dumps({
        "dirs": ["res://tests/"], "include_subdirs": True, "prefix": "test_"}))
    if files is None:
        files = {"prod.gd": node_src(),
                 "tests/unit/test_a.gd": gut_src(["test_a"])}
    for rel, text in files.items():
        write_rel(proj, rel, text)
    for stem in (features or ()):
        write_rel(proj, f"addons/gqt_gherkin/features/{stem}.feature",
                  f"Feature: {stem}\n  Scenario: s0\n")
    return proj


def make_rec(root, ident, script, lines, *, lane="test", arm="gut_full",
             verdict="green", classification=None, feature_key=None,
             feature_path=None, index=None, sha_cache=None) -> dict:
    return ls.make_record(
        root, lane=lane, arm=arm, identity=ident, script=script,
        lines=lines, verdict=verdict, classification=classification,
        feature_key=feature_key, feature_path=feature_path,
        gd_index=index, sha_cache=sha_cache)


def seed_ledger(proj, records=(), *, target_files=None,
                instrumentable_lines=None, meta_extra=None,
                index=None) -> str:
    from godot_qa_toolkit import gdself

    root = str(Path(proj).resolve())
    p_root = Path(root)
    if index is None:
        index = gdself.build_index(root)
    tf = (sorted(str(t).removeprefix("res://") for t in target_files)
          if target_files is not None
          else toolchain_face.production_gd_universe(root))
    inst = instrumentable_lines
    if inst is None:
        inst = {}
        for rec in records:
            for rel, lns in (rec.get("lines") or {}).items():
                inst.setdefault(rel, set()).update(int(x) for x in lns)
        inst = {rel: sorted(set(lns) | {2, 3}) for rel, lns in inst.items()}
        for rel in tf:
            inst.setdefault(rel, [2, 3])
    fi = {}
    for info in index["files"].values():
        rel = str(info["res"]).removeprefix("res://")
        fi[rel] = {"path": info["res"], "class_name": info.get("class_name"),
                   "stem": info.get("stem"), "autoload": info.get("autoload")}
    arms_state = {"gut_full": {"state": "valid", "bundles": 1,
                               "pairs": max(1, len(records)),
                               "probes_fired": 5, "vacuous": False}}
    fshas = {k: v[1] for k, v in map_facts.features_disk_sha256(p_root).items()}
    if fshas:
        arms_state["gherkin"] = {"state": "valid", "bundles": 1, "pairs": 1,
                                 "probes_fired": 2, "vacuous": False}
    meta = {
        "arms_state": arms_state,
        "file_sha256": {rel: sha256_file(p_root / rel) for rel in tf
                        if (p_root / rel).is_file()},
        "tests_face": map_facts.current_tests_face(root),
        "feature_sha256": fshas,
    }
    if meta_extra:
        meta.update(meta_extra)
    ls.put_records(root, list(records), meta_updates=meta)
    ls.merge_heads(root, {"target_files": tf, "instrumentable_lines": inst,
                          "file_identities": fi})
    return root


def bridge_warm_to_legacy_refresh(monkeypatch) -> None:
    """B08-2 (a) 缝桥接：warm 改走原生 refresh_ledger 后，旧阶梯契约测试
    经公开入口桥回 map_contract.refresh，保住原断言与判别力；B08-3 退役
    旧续新路径时随门面同批改钉。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap import map_contract as mc

    monkeypatch.setattr(le, "refresh_ledger", mc.refresh)
