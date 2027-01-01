"""SEE-1717 T-1（零行为拆分）：`measure risk` 单次装载地图闭包。

自 `risk/shadow.py` 物理迁移（该文件越过 800 行线）；`shadow.py` 经
`from .map_measure import map_scan_measure` 原路径再导出，测试与调用方
的导入面零变化。B07a 切源（SEE-1840）：图数据改自账本统一公开接口
一次批量装载（`ledger_entry.file_probe_coverage_batch` 取各目标 GUT 覆盖
行集、可插桩行集与 face_dirs，`execution_evidence` 取 probes_fired/臂
状态），不再直读 `.qa-cache/attribution-map.json`、不再设
`map_fp_for_doc` 旧 recipe 指纹校验门（改判账本新鲜/统一接口 `stale`），
按 P6 在输出披露 `stale`/`expired_tests`（完全无未过期记录的文件按既有
无覆盖语义处理）；`target_sha256` 按 P10 取批量包值（记录 `input_files`
优先、无记录回落当前盘上 sha），`recipe_hash` 兼容键按 P10 填账本摘要
（保持键存在且契约注明不用于判新鲜）。地图不可读（无账本）→ 闭包具名
run_error，不落 0% 覆盖。
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.digest import sha256_text


def map_scan_measure(project_root: str, core_tests: str = "res://tests/unit/"):
    """SEE-1717 GQT-017/§SPEC-023：单次装载的覆盖查找闭包——`measure
    risk` 不再对每个（文件 × 测试面）各自走一轮 `run_coverage`（其内含
    契约校验/选面/证据编排，目标数增长时线性放大）。

    两车道（`measure(label, source, tests_glob, lane=...)`）：

    - `lane="core"`：unit 面诊断（GUT 臂 face 过滤投影；不含 gherkin 边），
      只进 `coverage_diagnostic`，不出分；
    - `lane="score"`：出分车道 = GUT 臂（`tests_glob` 为 `--full-tests`
      非默认面时按该目录取，None = 全臂）∪ Gherkin 臂行事实，二者各与
      可执行行取交后由 `coverage/union.py::union_file` 判定并集（复用
      `measure run` 的既有实现，不另写一套）；臂无效/缺席（disabled
      占位）→ 具名 `union_invalid:` 不出分——与 `measure run` 的无分
      口径一致（D-013 Owner 裁决）。

    §SPEC-023（D-012 默认）：两车道都不写覆盖派生缓存。

    S-1（Leader 复核）：覆盖行集仍由行事实单源给出（B07a 起为账本批量
    探针覆盖；face 过滤/身份归属见 `_face_scripts` 与 `_face_covered`），
    本闭包只把**数据装载降为一次**（一次批量取逐文件包，逐文件查询零
    二次装载）。

    并集判定的身份替身：账本不存 run_uuid / probe manifest 摘要，故以
    「臂名 + 行事实」摘要作 run_uuid 替身（同账本两臂必异，保留
    run_uuid_reuse 判定）、以账本级探针面摘要作 probe manifest 替身
    （同账本两臂必同；跨账本拼接必失配）。S-4：`probes_fired` 非数字时
    按 0 处理（具名不抛）。无账本 → 具名 run_error（不伪造覆盖）。"""
    from pathlib import Path as _P

    from godot_qa_toolkit.attrmap import ledger_entry as _le
    from godot_qa_toolkit.coverage.mapping import filter_selection_face
    from godot_qa_toolkit.coverage.union import UNION_VERSION, union_file
    from godot_qa_toolkit.digest import canonical_json

    root = _P(project_root)
    root_s = str(root)
    import time as _time

    t0 = _time.monotonic()
    try:
        st = _le.freshness_state(root_s)
    except Exception:  # noqa: BLE001 — 账本读门异常与无账本同径（run_error）
        st = {"present": False}
    scan_wall = round(_time.monotonic() - t0, 3)
    packs: "dict | None" = None
    if st.get("present"):
        try:
            universe = _le.target_universe(root_s)
            packs = _le.file_probe_coverage_batch(root_s, universe)
        except Exception:  # noqa: BLE001 — 装载失败同旧图不可读形态
            packs = None
    ev = _le.execution_evidence(root_s)
    probes_fired = 0
    probes_error: "str | None" = None
    try:
        probes_fired = int(ev.get("probes_fired") or 0)
    except (TypeError, ValueError):
        # S-4：非数字执行证据 = 具名 malformed（与旧路径
        # _cov_probes_evidence 的失败语义一致），不抛裸 ValueError。
        probes_error = ("attribution map execution evidence malformed "
                        "(probes_fired not numeric)")
    gut_state = ev.get("gut_state") or {}
    gherkin_state = ev.get("gherkin_state") or {}
    # 账本级探针面摘要（union 臂记录的 probe manifest 替身；同账本两臂
    # 必同，跨账本拼接必失配）——universe 全表可插桩行一次算齐。
    manifest_sha = ""
    recipe_hash = ""
    if packs is not None:
        manifest_sha = sha256_text(canonical_json(
            {r: packs[r]["instrumentable_lines"] for r in sorted(packs)}))
        # P10：`recipe_hash` 兼容键填账本摘要（freshness_state 组装单源的
        # 确定性投影）；契约注明该字段在账本来源下不用于判新鲜。
        recipe_hash = sha256_text(canonical_json(st))

    def _empty_pack() -> dict:
        return {"covered_lines": [], "instrumentable_lines": [],
                "line_scripts": {}, "test_rows": {}, "script_rows": {},
                "face_dirs": {}, "stale": True, "expired_tests": [],
                "gherkin_lines": [],
                "execution": {"arms_valid": bool(ev.get("arms_valid")),
                              "probes_fired": probes_fired,
                              "state": gut_state.get("state")}}

    def _face_scripts(pack: dict) -> "list[str]":
        """选面候选：行事实脚本集（账本记录 script 恢复的 res:// 全路径）
        ∪ 脚本窗口记录路径；零行事实回落账本 tests_face 全集（face_dirs
        裸名 → 目录重建 res:// 路径，与旧图 tests_face 键集同口径）。"""
        if pack.get("test_rows") or pack.get("script_rows"):
            return sorted({s for ss in (pack.get("line_scripts") or {}).values()
                           for s in ss}
                          | set(pack.get("script_rows") or {}))
        return sorted({f"res://{d}/{n}"
                       for n, ds in (pack.get("face_dirs") or {}).items()
                       for d in ds})

    def _face_covered(pack: dict, sel: "list[str]") -> "set[int]":
        """face 过滤后的覆盖行集（选中脚本 ∩ 行事实；批量包为全量装载，
        逐车道本地裁剪与旧 matcher 归属逐点等价）。"""
        face_set = set(sel)
        covered = {int(ln) for ln, ss in (pack.get("line_scripts") or {}).items()
                   if face_set & set(ss)}
        covered |= {int(ln) for s, rows in (pack.get("script_rows") or {}).items()
                    if s in face_set for ln in rows}
        return covered

    def _gut_projection(rel: str, tests_glob: "str | None") -> tuple:
        """GUT 臂 face 过滤投影（两车道共用；不写覆盖缓存）。"""
        pack = (packs or {}).get(rel)
        if pack is None:
            # 宇宙外 rel：零行事实零可插桩面（与旧图缺键同径）。
            pack = _empty_pack()
        if not (pack.get("execution") or {}).get("arms_valid"):
            # 原投影链 arms_valid 拒绝门保留（臂无效 → 具名 run_error）。
            return None, None, "projection_failed: attribution map arms invalid"
        identities = _face_scripts(pack)
        try:
            sel = (list(filter_selection_face(identities, tests_glob))
                   if tests_glob else identities)
        except Exception as e:  # noqa: BLE001 — 旧 _cov_fail 形态：单文件
            # 具名 run_error（如 empty selection face 哨兵），不炸整批。
            return None, None, f"projection_failed: {e}"
        covered = _face_covered(pack, sel)
        try:
            inst = {int(x) for x in (pack.get("instrumentable_lines") or [])}
        except (TypeError, ValueError):
            inst = set()
        return (covered & inst if inst else covered), inst, None

    def _arm_record(arm: str, rel: str, lines: set, inst: set,
                    state_rec: dict) -> dict:
        """账本事实 → union_file 臂记录（run_uuid/probe manifest 为账本内
        确定性替身，见函数 docstring）。"""
        state = state_rec.get("state") or "disabled"
        reason = state_rec.get("invalid_reason")
        if reason is None and state != "valid":
            reason = state
        facts = canonical_json({"arm": arm, "file": rel,
                                "lines": sorted(lines)})
        return {
            "arm": arm,
            "run_uuid": sha256_text(facts),
            "file": rel,
            "target_sha256": (packs or {}).get(rel, {}).get("target_sha256", ""),
            "probe_manifest_sha256": manifest_sha,
            "recipe_hash": recipe_hash,
            "state": state,
            "state_reason": reason,
            "C": {rel: sorted(lines)},
            "I": {rel: len(inst)},
            "probes_total": len(inst),
            "wall_s": 0.0,
        }

    def measure(label: str, source: str, tests_glob: "str | None",
                lane: str = "core") -> dict:
        if packs is None:
            return {"ok": False,
                    "summary": {"run_error": True,
                                "error": "attribution map unavailable"}}
        if probes_error is not None:
            return {"ok": False,
                    "summary": {"run_error": True, "error": probes_error}}
        rel = str(label)
        if rel.startswith("res://"):
            rel = rel[len("res://"):]
        gut_covered, inst, why = _gut_projection(rel, tests_glob)
        if why is not None:
            return {"ok": False,
                    "summary": {"run_error": True, "error": why}}
        inst = inst or set()
        pack = (packs or {}).get(rel) or _empty_pack()
        base_summary = {
            "total_lines": len(inst) if inst else len(gut_covered),
            # 执行证据哨兵：来自账本 arms_state（建账时探针确实点火）
            # ——投影的执行证据单源。
            "probes_fired": probes_fired,
            "probes_source": "map_arms_state",
            # P6：过期未补记录不得静默当完整覆盖——逐文件披露 stale 与
            # 过期测试身份（完全无未过期记录按既有无覆盖语义处理）。
            "stale": bool(pack.get("stale")),
            "expired_tests": list(pack.get("expired_tests") or []),
            "wall_s": scan_wall,
        }
        if lane != "score":
            return {"ok": True,
                    "summary": {**base_summary,
                                "hits_lines": sorted(gut_covered),
                                "covered_lines": len(gut_covered)}}
        gh_lines = set(pack.get("gherkin_lines") or [])
        gh_lines = gh_lines & inst if inst else gh_lines
        gut_rec = _arm_record("gut_full", rel, gut_covered, inst, gut_state)
        gh_rec = _arm_record("gherkin", rel, gh_lines, inst, gherkin_state)
        verdict = union_file(gut_rec, gh_rec)
        if not verdict.get("valid"):
            return {"ok": False,
                    "summary": {"run_error": True,
                                "error": ("union_invalid: "
                                          f"{verdict.get('invalid_reason')}")}}
        union_hits: set[int] = set()
        for row in verdict["union"]["per_fid"]:
            union_hits |= set(row["covered_line_ids"])
        return {"ok": True,
                "summary": {
                    **base_summary,
                    "hits_lines": sorted(union_hits),
                    "covered_lines": len(union_hits),
                    "coverage_caliber": "two_arm_union",
                    "union": {
                        "verdict": UNION_VERSION,
                        "valid": True,
                        "invalid_reason": None,
                        "arms": [
                            {"arm": "gut_full",
                             "covered": len(gut_covered),
                             "lines": sorted(gut_covered),
                             "state": gut_rec["state"]},
                            {"arm": "gherkin",
                             "covered": len(gh_lines),
                             "lines": sorted(gh_lines),
                             "state": gh_rec["state"]},
                        ],
                        "gherkin_contribution_lines": sorted(
                            gh_lines - gut_covered),
                    },
                }}

    return measure
