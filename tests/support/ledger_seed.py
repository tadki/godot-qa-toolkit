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


def seed_gut_ledger(tmp_path, name="p", shared=False):
    """B08-3a 测试账本种子：t1/t2 两条测试基线新鲜；shared=True 同绑 prod.gd
    （全集触发全量），否则 t1→prod.gd / t2→other.gd（局部触发增量）。"""
    gut = gut_src(["t1", "t2"])
    files = {
        "prod.gd": "extends Node\nfunc f():\n\treturn 1\n",
        "other.gd": "extends Node\nfunc g():\n\treturn 2\n",
        "tests/unit/test_a.gd": gut,
        ".gutconfig.json": '{"dirs": ["res://tests/"]}',
        "project.godot": "config_version=5\n",
    }
    proj = make_project(Path(tmp_path), name, files=files, features=())
    l1 = {"prod.gd": [2]}
    l2 = {"prod.gd": [2]} if shared else {"other.gd": [2]}
    r1 = make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                  "res://tests/unit/test_a.gd", l1)
    r2 = make_rec(str(proj), "res://tests/unit/test_a.gd::t2",
                  "res://tests/unit/test_a.gd", l2)
    seed_ledger(proj, [r1, r2])
    return proj


def seed_from_doc(proj, doc: dict) -> Path:
    """B08-3a (a) 夹具供面：把既有测试构造的 doc 行/红判事实种进账本（只供测试）。

    读取 `arms.gut_full.test_to_lines` 与 `test_verdicts` 合成记录并用
    `seed_ledger` 落账本；基线即账本新鲜，后续改盘由账本失配驱动。"""
    arms = (doc.get("arms") or {}).get("gut_full") or {}
    t2l = arms.get("test_to_lines") or {}
    verdicts = doc.get("test_verdicts") or {}
    records = []
    for ident, by_file in t2l.items():
        v = verdicts.get(ident) or {}
        if str(ident).startswith("gherkin://"):
            continue
        lines = {rel: list(lns) for rel, lns in (by_file or {}).items() if lns}
        s_res = str(ident).split("::")[0]
        rec = make_rec(str(proj), ident, s_res, lines,
                       verdict=v.get("verdict", "green"),
                       classification=v.get("classification"))
        records.append(rec)
    inst = {rel: list(lns) for rel, lns in
            (doc.get("instrumentable_lines") or {}).items()}
    seed_ledger(proj, records, instrumentable_lines=inst or None)
    return Path(proj)


class FakeLegRunner:
    """公开契约假执行原语（记录分流参数、可注入异常，零引擎零租约）。"""

    def __init__(self, *, lines=None, verdict="green", raise_exc=None):
        self.calls = {"inst": [], "uninst": [], "gh": []}
        self.lines = lines or {}
        self.verdict = verdict
        self.raise_exc = raise_exc

    def _gut_payload(self, scripts_res, *, probe_measured):
        t2l, verdicts, ran_idents = {}, {}, []
        for s_res in scripts_res:
            ident = f"{s_res}::test_a"
            t2l[ident] = {k: list(v) for k, v in self.lines.items()}
            verdicts[ident] = {"verdict": self.verdict, "classification": None}
            ran_idents.append(ident)
        return {
            "probe_measured": probe_measured, "test_to_lines": t2l,
            "script_to_lines": {}, "test_to_functions": {},
            "script_to_functions": {}, "verdicts": verdicts,
            "ran_idents": ran_idents, "executed_scripts": list(scripts_res),
            "not_run": [], "timed_out": [], "csv_log_paths": [],
            "csv_completed_scripts": [], "csv_missing_paths": [],
            "parallelism": 1,
        }

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, *, gut_dirs=None,
                                 run_uuid=None, recipe=None, env_extra=None,
                                 workers=None, renew_budget_s=None,
                                 machine_snapshot=None, slot_executor=None):
        self.calls["inst"].append({
            "instrument_rels": sorted(instrument_rels),
            "script_names": sorted(script_names), "timeout_s": timeout_s})
        if self.raise_exc is not None:
            raise self.raise_exc
        all_res = toolchain_face.gut_test_scripts(project_root)
        wanted = {Path(s).name for s in script_names}
        scripts_res = sorted({r for r in all_res if Path(r).name in wanted})
        p = self._gut_payload(scripts_res, probe_measured=True)
        p["leg_evidence"] = {"bundles": len(instrument_rels) or 1,
                             "probes_fired": 3, "vacuous": False}
        return p

    def measure_gut_uninstrumented(self, project_root, script_rels,
                                   timeout_s, *, csv_log_path=None,
                                   gut_dirs=None, mark_current_test=True,
                                   workers=None, renew_budget_s=None,
                                   machine_snapshot=None):
        self.calls["uninst"].append({
            "script_rels": sorted(script_rels),
            "mark_current_test": mark_current_test})
        if self.raise_exc is not None:
            raise self.raise_exc
        assert mark_current_test is True
        scripts_res = [s if s.startswith("res://") else "res://" + s
                       for s in script_rels]
        return self._gut_payload(scripts_res, probe_measured=False)

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, *, run_uuid=None, recipe=None, shards=None,
                        renew_budget_s=None, machine_snapshot=None):
        self.calls["gh"].append({"feature_keys": sorted(feature_keys),
                                 "instrument_rels": sorted(instrument_rels),
                                 "shards": shards})
        if self.raise_exc is not None:
            raise self.raise_exc
        t2l = {f"gherkin://feature/{k}::sc_1": dict(self.lines)
               for k in feature_keys}
        return {
            "test_to_lines": t2l, "test_to_functions": {},
            "verdicts": {i: {"verdict": "green"} for i in t2l},
            "feature_keys": list(feature_keys), "not_run": [],
            "feature_rels": {k: f"addons/gqt_gherkin/features/{k}.feature"
                             for k in feature_keys},
        }


def install_no_map_perf_wrap(monkeypatch) -> None:
    """perf 包装直通（仍跑真实 mc.refresh 原生闭环，零机器租约等待）。"""
    from godot_qa_toolkit.attrmap import map_contract, map_disclosure

    def _wrap(run, project_root, *, shard_width=None, gherkin_shards=None):
        sw = map_contract.resolve_map_shard_width(shard_width)[0]
        gs = map_contract.resolve_map_gherkin_shards(gherkin_shards)[0]
        return dict(run(sw, gs)), None

    monkeypatch.setattr(map_disclosure, "_run_refresh_with_map_perf", _wrap)
