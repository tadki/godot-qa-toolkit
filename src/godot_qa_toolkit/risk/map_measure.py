"""SEE-1717 T-1（零行为拆分）：`measure risk` 单次装载地图闭包。

自 `risk/shadow.py` 物理迁移（该文件越过 800 行线）；`shadow.py` 经
`from .map_measure import map_scan_measure` 原路径再导出，测试与调用方
的导入面零变化。函数体逐语句原样迁移；`_read_latest_map_doc` 的
docstring 按 T-5 改为与实际行为一致（不可读 = 闭包具名 run_error，
不落 0% 覆盖）。
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.digest import sha256_text


def _read_latest_map_doc(map_path: Path) -> "tuple":
    """一次读入最新地图 doc（SEE-1717 GQT-017 单次装载点；测试以此为
    装载计数锚）。不可读返回 (None, 0.0)——闭包按具名 run_error 拒绝
    出分（"attribution map unavailable"），不伪造覆盖、不落 0%。"""
    import json as _json
    import time as _time

    t0 = _time.monotonic()
    try:
        doc = _json.loads(map_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    return doc, round(_time.monotonic() - t0, 3)


def map_scan_measure(project_root: str, core_tests: str = "res://tests/unit/"):
    """SEE-1717 GQT-017/§SPEC-023：单次装载的覆盖查找闭包——`measure
    risk` 不再对每个（文件 × 测试面）各自走一轮 `run_coverage`（其内含图
    的契约校验/选面/证据编排，目标数增长时线性放大）。

    两车道（`measure(label, source, tests_glob, lane=...)`）：

    - `lane="core"`：unit 面诊断（GUT 臂 face 过滤投影；不含 gherkin 边），
      只进 `coverage_diagnostic`，不出分；
    - `lane="score"`：出分车道 = GUT 臂（`tests_glob` 为 `--full-tests`
      非默认面时按该目录取，None = 全臂）∪ Gherkin 臂行事实，二者各与
      可执行行取交后由 `coverage/union.py::union_file` 判定并集（复用
      `measure run` 的既有实现，不另写一套）；臂无效/缺席（disabled
      占位）→ 具名 `union_invalid:` 不出分——与 `measure run` 的无分
      口径一致（D-013 Owner 裁决）。

    §SPEC-023（D-012 默认）：两车道都 `write_cache=False`——`measure
    risk` 不写覆盖缓存条目；mutation 预筛不受影响（仍带身份包先读缓存、
    未命中再从图投影）。同配方复跑已删除（每文件恰好两次查询）。

    S-1（Leader 复核）：覆盖行集仍由 coverage 模块的既有投影给出（单源
    ——`coverlink.project_coverage_from_map` 承接身份归属、拒绝门、
    instrumentable 交集、face 过滤等全部既有行为），本闭包只把**图的
    装载降为一次**（doc 一次读入，逐文件查询零二次装载）。

    并集判定的身份替身：地图不存 run_uuid / probe manifest 摘要，故以
    「臂名 + 行事实」摘要作 run_uuid 替身（同图两臂必异，保留
    run_uuid_reuse 判定）、以图级探针面摘要作 probe manifest 替身（同图
    两臂必同；跨图拼接必失配）。S-4：`arms_state.probes_fired` 非数字时
    按 0 处理（具名不抛）。地图不可读 → 具名 run_error（不伪造覆盖）。"""
    from pathlib import Path as _P

    from godot_qa_toolkit.coverage.mapping import (filter_selection_face,
                                    gherkin_projection_lines)
    from godot_qa_toolkit.coverage.union import UNION_VERSION, union_file
    from godot_qa_toolkit.digest import canonical_json
    from godot_qa_toolkit.coverlink import (map_fp_for_doc,
                                      project_coverage_from_map)

    root = _P(project_root)
    map_path = root / ".qa-cache" / "attribution-map.json"
    doc, scan_wall = _read_latest_map_doc(map_path)
    rows_all = {}
    tests_face_all: dict = {}
    probes_fired = 0
    probes_error: "str | None" = None
    map_fp: "dict | None" = None
    garm: dict = {}
    gherkin_state: dict = {}
    arm_states: dict = {}
    manifest_sha = ""
    if isinstance(doc, dict):
        arms = doc.get("arms") or {}
        rows_all = (arms.get("gut_full") or {}).get("line_to_tests") or {}
        garm = arms.get("gherkin") or {}
        tests_face_all = doc.get("tests_face") or {}
        arm_states = doc.get("arms_state") or {}
        gherkin_state = arm_states.get("gherkin") or {}
        try:
            probes_fired = int(
                (arm_states.get("gut_full") or {}).get("probes_fired") or 0)
        except (TypeError, ValueError):
            # S-4：非数字执行证据 = 具名 malformed（与旧路径
            # _cov_probes_evidence 的失败语义一致），不抛裸 ValueError。
            probes_error = ("attribution map execution evidence malformed "
                            "(probes_fired not numeric)")
        # 图级探针面摘要（union 臂记录的 probe manifest 替身；同图两臂
        # 必同，跨图拼接必失配）。
        manifest_sha = sha256_text(canonical_json(
            doc.get("instrumentable_lines") or {}))
        # SEE-1717 S-10：地图级指纹一次算齐（地图内容/执行证据/测试面
        # 三族摘要），逐文件投影复用——不再逐文件复算整图摘要。
        map_fp = map_fp_for_doc(str(root), doc, tests_face_all)

    def _gut_projection(rel: str, tests_glob: "str | None") -> tuple:
        """GUT 臂 face 过滤投影（两车道共用；write_cache=False）。"""
        rows = rows_all.get(rel) or {}
        # 行事实身份是 `script.gd::test`——投影缝按脚本段归属（见
        # _projection_matcher），这里归一到脚本路径。
        identities = sorted({str(t).split("::", 1)[0]
                             for tests in rows.values() for t in tests},
                            key=str)
        if not identities:
            # 无行事实的合成/新图（virgin 首触等）——候选身份回落地图
            # tests_face（selection 面 = 映射中的测试脚本集；键为仓内相对
            # 路径，补 res:// 前缀与行事实身份同口径）。
            identities = sorted(
                {(k if k.startswith("res://") else f"res://{k}")
                 for k in tests_face_all.keys()}, key=str)
        try:
            sel = (list(filter_selection_face(identities, tests_glob))
                   if tests_glob else identities)
        except Exception as e:  # noqa: BLE001 — 旧 _cov_fail 形态：单文件
            # 具名 run_error（如 empty selection face 哨兵），不炸整批。
            return None, None, f"projection_failed: {e}"
        covered, why = project_coverage_from_map(
            str(root), doc, str(root / rel), sel, tests_glob,
            current_recipe_pristine=doc.get("recipe_hash_pristine"),
            tests_face=doc.get("tests_face"), map_fp=map_fp,
            write_cache=False)
        if covered is None:
            return None, None, f"projection_failed: {why}"
        try:
            inst = {int(x) for x in
                    ((doc.get("instrumentable_lines") or {}).get(rel) or [])}
        except (TypeError, ValueError):
            inst = set()
        return (covered & inst if inst else covered), inst, None

    def _arm_record(arm: str, rel: str, lines: set, inst: set,
                    state_rec: dict) -> dict:
        """地图事实 → union_file 臂记录（run_uuid/probe manifest 为
        图内确定性替身，见函数 docstring）。"""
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
            "target_sha256": (doc.get("file_sha256") or {}).get(rel, ""),
            "probe_manifest_sha256": manifest_sha,
            "recipe_hash": doc.get("recipe_hash_pristine"),
            "state": state,
            "state_reason": reason,
            "C": {rel: sorted(lines)},
            "I": {rel: len(inst)},
            "probes_total": len(inst),
            "wall_s": 0.0,
        }

    def measure(label: str, source: str, tests_glob: "str | None",
                lane: str = "core") -> dict:
        if doc is None:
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
        base_summary = {
            "total_lines": len(inst) if inst else len(gut_covered),
            # 执行证据哨兵：来自地图 arms_state（建图时探针确实点火）
            # ——投影的执行证据单源。
            "probes_fired": probes_fired,
            "probes_source": "map_arms_state",
            "wall_s": scan_wall,
        }
        if lane != "score":
            return {"ok": True,
                    "summary": {**base_summary,
                                "hits_lines": sorted(gut_covered),
                                "covered_lines": len(gut_covered)}}
        gh_lines = gherkin_projection_lines(garm, rel)
        gh_lines = gh_lines & inst if inst else gh_lines
        gut_rec = _arm_record("gut_full", rel, gut_covered, inst,
                              arm_states.get("gut_full") or {})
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
