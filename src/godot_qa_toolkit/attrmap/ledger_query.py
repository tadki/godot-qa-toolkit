"""SEE-1805 §SPEC-007/008 与 SEE-1807 D18：公开查询——``line_to_features``
（按行查覆盖它的测试与 feature；过期显式标出、保留数据不拒查；裁定⑦ 夹具窗口
单列；B02 起无 heads 不回退旧图，如实返回空集 + ``stale=True`` + ``map_missing``）
的实体实现，以及 ``select_tests`` 的薄委托（B03 起选测唯一实现迁至
``ledger_select``）与只读账本探针覆盖/判定/文件身份查询组。

依赖：模块级 ledger_store / ledger_key（单向链尾）；函数内按需延迟取
ledger_gate / map_facts / map_errors / test_identity / gdself / toolchain_face
公开函数。本模块不读旧图文件、不调 ``assert_map_fresh``（旧 ``_legacy_fallback``
与专属 helper 已随 SEE-1807 B02 删除）。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_facts import in_selection_face

FEATURES_REL_PREFIX = "addons/gqt_gherkin/features/"


def _get(doc, key):
    """缺安全读取（不设默认）：``(doc or {}).get(key)``。"""
    return (doc or {}).get(key)


def _of(doc, key) -> dict:
    """缺安全字典读取：``(doc or {}).get(key) or {}``。"""
    return _get(doc, key) or {}


def _seq(doc, key) -> tuple:
    """缺安全序列读取：``(doc or {}).get(key) or ()``。"""
    return _get(doc, key) or ()


# ───────────────── line_to_features（裁定⑦） ─────────────────


def _empty_result(rel: str, line: int) -> dict:
    return {"rel": str(rel), "line": int(line), "tests": [],
            "features": [], "script_windows": [], "expired_tests": [],
            "expired_features": [], "expired_script_windows": [],
            "stale": False, "gherkin_stale": False, "details": []}


def _feature_key_of_record(rec: dict) -> "str | None":
    key = rec.get("feature_key")
    if key:
        return str(key)
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    return gherkin_feature_of(str(rec.get("identity")))


def _hit_identity(rec, rel, line) -> "str | None":
    """记录 ``lines`` 命中 ``(rel, line)`` → 身份；未命中 None。"""
    by_rel = _of(rec, "lines")
    if str(rel) not in by_rel:
        return None
    if int(line) not in {int(v) for v in by_rel.get(str(rel)) or []}:
        return None
    return str(rec.get("identity"))


def _absorb_candidate(rec, expired, out) -> None:
    """H-4：主列表收全部命中记录（保留数据），过期项**额外**进
    ``expired_*``（「保留同时显式标出」，D11）。"""
    ident = str(rec.get("identity"))
    if rec.get("lane") == ls.LANE_SCRIPT:
        out["script_windows"].append(ident)
        if expired:
            out["expired_script_windows"].append(ident)
        return
    out["tests"].append(ident)
    key = _feature_key_of_record(rec)
    if key:
        out["features"].append(key)
        if expired:
            out["expired_features"].append(key)
    if expired:
        out["expired_tests"].append(ident)


def _scan_candidates(root, rel, line, sha_cache, provider_cache, deps,
                     out) -> None:
    """逐记录：命中 → 失配判过期 → 分类；Gherkin 过期标 ``gherkin_stale``。"""
    for rec in ls.current_records(root):
        ident = _hit_identity(rec, rel, line)
        if ident is None:
            continue
        mm = lk.record_mismatches(root, rec, decl_deps=deps,
                                  sha_cache=sha_cache,
                                  provider_cache=provider_cache)
        expired = bool(mm)
        _absorb_candidate(rec, expired, out)
        if rec.get("arm") == ls.ARM_GHERKIN and expired:
            out["gherkin_stale"] = True
        if expired:
            out["details"].extend(mm)


def _dedupe_and_stale(out) -> None:
    """主列表去重排序；``stale`` = 任一 expired_* 非空。"""
    for key in ("tests", "features", "script_windows",
                "expired_tests", "expired_features",
                "expired_script_windows"):
        out[key] = sorted(set(out[key]))
    out["stale"] = bool(out["expired_tests"]
                        or out["expired_features"]
                        or out["expired_script_windows"])


def _ledger_candidates(root: str, rel: str, line: int,
                       sha_cache: dict, provider_cache: dict,
                       deps) -> dict:
    out = _empty_result(rel, line)
    _scan_candidates(root, rel, line, sha_cache, provider_cache, deps, out)
    _dedupe_and_stale(out)
    return out


def _unusable_details(kind, reason) -> list:
    """整体不可用/缺席/失配的具名 details 形状。"""
    return [{"identity": None, "kind": kind, "file": None, "reason": reason}]


def _missing_ledger_result(rel: str, line: int) -> dict:
    """无账本 heads 的纯账本结果：全空集 + ``stale=True`` + ``map_missing``（P2），不回读旧图。"""
    out = _empty_result(rel, line)
    out["stale"] = True
    out["details"] = _unusable_details("map_missing", "map_missing")
    return out


def _normalize_rel_arg(root: str, rel) -> str:
    """M-3：``rel`` 归一为仓相对 rel——``res://`` 剥前缀；绝对路径
    resolve 后相对项目根（不在项目内抛 ``ValueError``）；其余按仓相对
    原样。"""
    raw = str(rel)
    if raw.startswith("res://"):
        return raw[len("res://"):]
    p = Path(raw)
    if p.is_absolute():
        try:
            return str(p.resolve().relative_to(Path(root).resolve()))
        except ValueError:
            raise ValueError(
                f"rel {rel!r} is outside the project root "
                f"{root}") from None
        except OSError as e:
            raise ValueError(f"rel {rel!r} cannot be resolved: {e}") from e
    return raw


def _normalize_line_arg(line) -> int:
    """M-3：``line`` 必须是非布尔正整数，否则 ``ValueError``。"""
    if isinstance(line, bool) or not isinstance(line, int) or line <= 0:
        raise ValueError(
            f"line must be a positive integer, got {line!r}")
    return line


def line_to_features(project_root, rel, line) -> dict:
    """按行查覆盖它的测试与 feature（D11/D18 公开查询）：方法行事实口径
    ``tests``/``features`` 收全部命中记录，过期项同时进 ``expired_*``
    显式标出（保留数据不拒查）；夹具窗口 ``script_windows``/
    ``expired_script_windows`` 单列；Gherkin 记录过期时 ``gherkin_stale``
    标出。无账本 heads 不回退旧图（返回 ``_missing_ledger_result``）。
    S1：共享局部 sha/provider 缓存。M-3：``rel`` 归一、``line`` 正整数校验。"""
    root = str(Path(project_root).resolve())
    rel_n = _normalize_rel_arg(root, rel)
    line_n = _normalize_line_arg(line)
    if ls.read_heads(root) is None:
        return _missing_ledger_result(rel_n, line_n)
    sha_cache: dict = {}
    provider_cache: dict = {}
    deps = ls.load_decl_deps(root)
    return _ledger_candidates(root, rel_n, line_n, sha_cache,
                              provider_cache, deps)


# ───────────────── select_tests（薄委托 ledger_select 单源，C1） ─────────────────


def select_tests(project_root, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """选测接口薄委托（B03 起唯一实现 `ledger_select.select_tests`）：三键
    `scripts`/`expired_unfilled`/`sources` 签名与契约不变，本模块不残留选测逻辑。"""
    from godot_qa_toolkit.attrmap import ledger_select

    return ledger_select.select_tests(
        project_root, changed_files, include_declared=include_declared,
        include_static=include_static, env_subkey_provider=env_subkey_provider)


# ───────────── SEE-1807 B01：只读账本覆盖/判定/身份查询（D18） ─────────────


def _as_res_path(s) -> str:
    text = str(s)
    return text if text.startswith("res://") else "res://" + text


def _scripts_set(scripts) -> "set | None":
    if scripts is None:
        return None
    return {_as_res_path(s) for s in scripts}


def _in_prefix(res: str, prefix_res) -> bool:
    return True if prefix_res is None else res.startswith(prefix_res)


def _record_script_res(rec: dict) -> str:
    script = rec.get("script")
    if script:
        return _as_res_path(script)
    ident = str(rec.get("identity") or "").partition("::")[0]
    return _as_res_path(ident)


def _tests_glob_prefix(tests_glob) -> "str | None":
    """`tests_glob` 目录前缀归一（None/空或 `.gqt-attr-select/` → None）。"""
    if not tests_glob:
        return None
    base = str(tests_glob)
    if base.startswith("res://"):
        base = base[len("res://"):]
    if ".gqt-attr-select/" in base:
        return None
    return "res://" + base.rstrip("/") + "/"


def _coverage_script_allowed(rec, prefix_res, scripts_set) -> bool:
    sres = _record_script_res(rec)
    return _in_prefix(sres, prefix_res) and (
        scripts_set is None or sres in scripts_set)


def _arm_probe_records(root: str, arm: str, prefix_res=None, scripts_set=None):
    for rec in ls.current_records(root):
        if rec.get("arm") != arm or rec.get("source") != ls.PROBE_SOURCE:
            continue
        if _coverage_script_allowed(rec, prefix_res, scripts_set):
            yield rec


def _rec_lines_on(rec: dict, rel_n: str) -> list:
    raw = _of(rec, "lines").get(rel_n) or ()
    return sorted({int(v) for v in raw})


def _empty_cov_acc() -> dict:
    return {"covered": set(), "line_scripts": {}, "test_rows": {},
            "script_rows": {}, "expired": set(), "any_expired": False}


def _absorb_lane_lines(rec: dict, lines: list, acc: dict) -> None:
    sres = _record_script_res(rec)
    if rec.get("lane") == ls.LANE_SCRIPT:
        acc["script_rows"].setdefault(sres, set()).update(lines)
        return
    ident = str(rec.get("identity"))
    for ln in lines:
        acc["line_scripts"].setdefault(str(ln), set()).add(sres)
    acc["test_rows"].setdefault(ident, set()).update(lines)


def _note_expired(acc: dict, rec: dict) -> None:
    acc["any_expired"] = True
    if rec.get("lane") == ls.LANE_TEST:
        acc["expired"].add(str(rec.get("identity")))


def _collect_probe_lines(root: str, rel_n: str, recs, deps: dict) -> dict:
    """聚合未过期 GUT 探针行；过期项只披露 `stale`/`expired_tests`（P6）。"""
    acc = _empty_cov_acc()
    sha_cache: dict = {}
    provider_cache: dict = {}
    for rec in recs:
        lines = _rec_lines_on(rec, rel_n)
        if not lines:
            continue
        mm = lk.record_mismatches(root, rec, decl_deps=deps,
                                  sha_cache=sha_cache, provider_cache=provider_cache)
        if mm:
            _note_expired(acc, rec)
            continue
        acc["covered"].update(lines)
        _absorb_lane_lines(rec, lines, acc)
    return acc


def _sorted_set_map(table: dict) -> dict:
    return {k: sorted(v) for k, v in sorted(table.items())}


def _face_dirs(heads) -> dict:
    """`heads.meta.tests_face` 的脚本裸名 → 目录列表索引（同 `_projection_face_dirs`）。"""
    out: dict = {}
    for face_rel in _of(_of(heads, "meta"), "tests_face"):
        rel = str(face_rel).removeprefix("res://")
        out.setdefault(Path(rel).name, set()).add(Path(rel).parent.as_posix())
    return {k: sorted(v) for k, v in sorted(out.items())}


def _execution_block(heads) -> dict:
    from godot_qa_toolkit.map_facts import arms_valid

    states = _of(_of(heads, "meta"), "arms_state")
    gut = _of(states, ls.ARM_GUT)
    return {"arms_valid": bool(arms_valid(states)),
            "probes_fired": gut.get("probes_fired"), "state": gut.get("state")}


def _probe_core(rel_n: str, inst: list, acc: dict, heads, stale: bool) -> dict:
    """单 rel 覆盖包 13 键组装（`file_probe_coverage` 与批量接口共用单源）。"""
    covered = sorted(acc["covered"])
    cov = len(covered)
    total = len(inst)
    pct = round(100.0 * cov / total, 2) if total else 100.0
    return {
        "rel": rel_n, "covered_lines": covered, "instrumentable_lines": inst,
        "covered_count": cov, "total_lines": total, "coverage_percent": pct,
        "line_scripts": _sorted_set_map(acc["line_scripts"]),
        "test_rows": _sorted_set_map(acc["test_rows"]),
        "script_rows": _sorted_set_map(acc["script_rows"]),
        "face_dirs": _face_dirs(heads), "stale": stale,
        "expired_tests": sorted(acc["expired"]), "execution": _execution_block(heads),
    }


def file_probe_coverage(project_root, rel, *, tests_glob=None, scripts=None) -> dict:
    """单文件 GUT 探针实测行覆盖：只用 `source="probe"` 未过期记录，过期披露不混入。"""
    root = str(Path(project_root).resolve())
    rel_n = _normalize_rel_arg(root, rel)
    heads = ls.read_heads(root)
    inst = sorted({int(v) for v in (_of(heads, "instrumentable_lines").get(rel_n) or ())})
    if heads is None:
        acc = _empty_cov_acc()
        stale = True
    else:
        deps = ls.load_decl_deps(root)
        recs = _arm_probe_records(root, ls.ARM_GUT, _tests_glob_prefix(tests_glob),
                                  _scripts_set(scripts))
        acc = _collect_probe_lines(root, rel_n, recs, deps)
        stale = bool(acc["any_expired"])
    return _probe_core(rel_n, inst, acc, heads, stale)


def _gherkin_lines_for(root: str, rel_ns: list, heads) -> dict:
    """Gherkin 臂 `valid` 时逐目标 rel 的行并集（一次装载记录）；臂缺席或
    非 `valid` 一律空表——invalid 臂的边不当命中披露（SEE-1631 口径）。"""
    out = {r: set() for r in rel_ns}
    if heads is None:
        return out
    gh_state = (_of(_of(heads, "meta"), "arms_state").get(ls.ARM_GHERKIN) or {})
    if gh_state.get("state") != "valid":
        return out
    rel_set = set(rel_ns)
    for rec in ls.current_records(root, arm=ls.ARM_GHERKIN):
        by_rel = _of(rec, "lines")
        for rel_n in rel_set:
            hit = by_rel.get(rel_n)
            if hit:
                out[rel_n].update(int(v) for v in hit)
    return out


def _target_sha256_for(root: str, rel_n: str, from_records) -> str:
    """P10 目标摘要：优先未过期探针记录 `input_files[rel]`（实测时刻一致），
    无记录回落目标当前盘上 sha，不可读为 `""`。"""
    val = from_records.get(rel_n)
    if isinstance(val, str) and val:
        return val
    from godot_qa_toolkit.digest import sha256_file

    try:
        return sha256_file(Path(root) / rel_n)
    except OSError:
        return ""


def _batch_records(root: str, records, tests_glob, scripts) -> list:
    """批量候选记录：复用列表与自装载同口径过滤（GUT 探针 + 面过滤）。"""
    prefix_res = _tests_glob_prefix(tests_glob)
    scripts_set = _scripts_set(scripts)
    if records is not None:
        return [r for r in records
                if r.get("arm") == ls.ARM_GUT
                and r.get("source") == ls.PROBE_SOURCE
                and _coverage_script_allowed(r, prefix_res, scripts_set)]
    return list(_arm_probe_records(root, ls.ARM_GUT, prefix_res, scripts_set))


def _batch_absorb_rec(rec: dict, hit_rels: list, accs: dict, mm,
                      sha_from_records: dict) -> None:
    """把一条记录的判定结果分发到命中的各 rel 累加器（过期只披露、未过期入行）。"""
    for rel_n in hit_rels:
        acc = accs[rel_n]
        lines = _rec_lines_on(rec, rel_n)
        if mm:
            _note_expired(acc, rec)
            continue
        acc["covered"].update(lines)
        _absorb_lane_lines(rec, lines, acc)
        val = (rec.get("input_files") or {}).get(rel_n)
        if isinstance(val, str) and val:
            sha_from_records.setdefault(rel_n, val)


def _batch_collect_accs(root: str, rel_ns: list, heads, records, tests_glob,
                        scripts) -> "tuple[dict, dict]":
    """批量聚合：一次装载逐记录分发到各 rel 累加器（记录级共享 sha/env
    缓存），返回 (accs, sha_from_records)。"""
    accs = {r: _empty_cov_acc() for r in rel_ns}
    sha_from_records: dict = {}
    if heads is None:
        return accs, sha_from_records
    deps = ls.load_decl_deps(root)
    sha_cache: dict = {}
    provider_cache: dict = {}
    for rec in _batch_records(root, records, tests_glob, scripts):
        hit_rels = [r for r in rel_ns if _of(rec, "lines").get(r)]
        if not hit_rels:
            continue
        mm = lk.record_mismatches(root, rec, decl_deps=deps,
                                  sha_cache=sha_cache,
                                  provider_cache=provider_cache)
        _batch_absorb_rec(rec, hit_rels, accs, mm, sha_from_records)
    return accs, sha_from_records


def file_probe_coverage_batch(project_root, rels, *, tests_glob=None,
                              scripts=None, heads=None, records=None) -> dict:
    """多文件批量 GUT 探针覆盖（SEE-1807 B07a 批量查询单源）：一次装载
    heads/记录/声明并复用同批 sha/env 缓存，逐 rel 返回与 `file_probe_coverage`
    同 13 键的覆盖包（另披露 `target_sha256`（P10）与 `gherkin_lines` 两个
    批量专用键；单文件接口签名与返回键不变）。

    `heads`/`records` 可传入外部已装载结果复用（`records` 为当前指针记录
    全量列表）；缺省自行装载。`tests_glob`/`scripts` 过滤口径与单文件版
    一致。无账本（heads 缺席）逐 rel 返回与单文件无账本同语义的全空包。"""
    root = str(Path(project_root).resolve())
    rel_ns = [_normalize_rel_arg(root, r) for r in (rels or ())]
    if heads is None:
        heads = ls.read_heads(root)
    inst_map = {r: sorted({int(v) for v in
                           (_of(heads, "instrumentable_lines").get(r) or ())})
                for r in rel_ns}
    gh_map = _gherkin_lines_for(root, rel_ns, heads)
    accs, sha_from_records = _batch_collect_accs(root, rel_ns, heads, records,
                                                 tests_glob, scripts)
    packs = {}
    for rel_n in rel_ns:
        stale = True if heads is None else bool(accs[rel_n]["any_expired"])
        pack = _probe_core(rel_n, inst_map[rel_n], accs[rel_n], heads, stale)
        pack["target_sha256"] = _target_sha256_for(root, rel_n, sha_from_records)
        pack["gherkin_lines"] = sorted(gh_map[rel_n])
        packs[rel_n] = pack
    return packs


def select_face_covered_lines(project_root, rel, *, tests_glob=None,
                              scripts=None) -> dict:
    """按选面求覆盖行（SEE-1840 B07b 单源）：`measure coverage`、
    `measure risk` 与 mutation 覆盖预筛三个消费入口的「选面脚本集 →
    covered 行集」推导**全仓仅此一处**，消费方不得再各自实现第二份。

    候选脚本集 = 该 `rel` 行事实的脚本身份段（账本记录 `script` 恢复的
    `res://` 全路径）∪ 脚本窗口记录路径；零行事实回落 `face_dirs`
    （`heads.meta.tests_face` 裸名→目录重建，与旧图 tests_face 键集同
    口径）。`tests_glob` 给定时按边界匹配过滤候选；`scripts` 给定时再按
    显式脚本集求交。covered = 候选脚本命中的 test 车道行 ∪ script 车道
    行，与可插桩行取交（无可插桩面时保持原 covered）。

    返回 `{"scripts": [...], "covered_lines": [...],
    "instrumentable_lines": [...], "empty_face": bool, "stale": bool}`；
    `empty_face` = 给了 `tests_glob` 且候选过滤后为空——消费方按各自域
    语义处置（coverage/risk 报空面哨兵、mutation 预筛回退不过滤）；
    `stale` = 覆盖该 rel 的记录任一过期（P6 披露）。`tests_glob` 含
    `.gqt-attr-select/`（selection 派生 glob）时不做目录截断（与
    `file_probe_coverage` 的 `tests_glob` 口径一致）。"""
    root = str(Path(project_root).resolve())
    rel_n = _normalize_rel_arg(root, rel)
    heads = ls.read_heads(root)
    inst = sorted({int(v) for v in
                   (_of(heads, "instrumentable_lines").get(rel_n) or ())})
    stale = True
    acc = _empty_cov_acc()
    if heads is not None:
        deps = ls.load_decl_deps(root)
        acc = _collect_probe_lines(
            root, rel_n,
            _arm_probe_records(root, ls.ARM_GUT, None, None), deps)
        stale = bool(acc["any_expired"])
    pack = _probe_core(rel_n, inst, acc, heads, stale)
    return select_face_covered_lines_from_pack(
        pack, tests_glob=tests_glob, scripts=scripts)


def select_face_covered_lines_from_pack(pack, *, tests_glob=None,
                                        scripts=None) -> dict:
    """纯推导层（无 IO）：`select_face_covered_lines` 装载后的单点推导，
    直接吃已装载覆盖包（`file_probe_coverage(_batch)` 系列包），供热路径
    消费方零二次装载复用（与单文件接口同实体、同返回形状）。"""
    candidates = {s for ss in pack["line_scripts"].values() for s in ss} \
        | set(pack["script_rows"])
    if not candidates:
        candidates = {f"res://{d}/{n}"
                      for n, ds in pack["face_dirs"].items() for d in ds}
    face_filter_on = bool(tests_glob) and ".gqt-attr-select/" \
        not in str(tests_glob)
    if face_filter_on:
        candidates = {s for s in candidates
                      if in_selection_face(s, str(tests_glob))}
    if scripts is not None:
        keep = {str(s) for s in scripts}
        candidates = {s for s in candidates if s in keep}
    face_set = set(candidates)
    covered = {int(ln) for ln, ss in pack["line_scripts"].items()
               if face_set & set(ss)}
    covered |= {int(ln) for s, rows in pack["script_rows"].items()
                if s in face_set for ln in rows}
    inst = set(pack["instrumentable_lines"])
    if inst:
        covered &= inst
    return {"scripts": sorted(candidates), "covered_lines": sorted(covered),
            "instrumentable_lines": sorted(inst),
            "empty_face": face_filter_on and not candidates,
            "stale": bool(pack.get("stale"))}


def target_selection_facts(project_root, rel) -> dict:
    """单目标选面事实包（SEE-1840 B08-1 查询单源）：一次装载（heads +
    当前指针记录）同时给出统一新鲜状态（R+M+T，全量评估恰一次）与该
    rel 的探针覆盖包、宇宙在场、文件绑定与 GUT 测试身份的函数面——
    `truth_select` 文件级/行级/函数级选面共用，目标内零二次装载（显式
    返回给各解析层复用，无模块级缓存）。

    返回 `{present, fresh, mismatches, pack, in_universe,
    file_sha256_bound, test_functions}`；无账本 `present=False`、pack 为
    None。`file_sha256_bound` = 绑定该 rel 的当前记录输入摘要存在且全部
    与当前盘上 sha 一致（任一漂移即 False——宁严不宽）。`test_functions`
    = 当前 GUT 臂 test 车道探针记录（行事实覆盖该 rel）的
    `{identity: 排序函数面}`。只读零写盘。"""
    from godot_qa_toolkit.attrmap import ledger_gate
    from godot_qa_toolkit.digest import sha256_file

    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    if heads is None:
        return {"present": False, "fresh": False, "mismatches": [],
                "pack": None, "in_universe": False,
                "file_sha256_bound": False, "test_functions": {}}
    rel_n = _normalize_rel_arg(root, rel)
    records = lk.load_ledger_records(root, heads)
    state = ledger_gate.records_state(root, heads=heads, records=records)
    pack = file_probe_coverage_batch(root, [rel_n], heads=heads,
                                     records=records)[rel_n]
    universe = {str(r).removeprefix("res://")
                for r in _seq(heads, "target_files")}
    test_functions: dict = {}
    for rec in records:
        if rel_n not in _of(rec, "lines"):
            continue
        if (rec.get("lane") == ls.LANE_TEST
                and rec.get("arm") == ls.ARM_GUT
                and rec.get("source") == ls.PROBE_SOURCE):
            test_functions[str(rec.get("identity"))] = sorted(
                set(rec.get("functions") or ()))
    # file_sha256_bound：注册层绑定（heads.meta.file_sha256[rel] 与当前
    # 盘上 sha 一致——与旧图 doc.file_sha256 同概念；零引用文件同样经
    # 注册绑定，T 差集漂移在 R+M+T 内具名）。
    meta_sha = ((_of(heads, "meta") or {}).get("file_sha256") or {}).get(rel_n)
    try:
        disk_sha = sha256_file(Path(root) / rel_n)
    except OSError:
        disk_sha = None
    bound = isinstance(meta_sha, str) and bool(meta_sha) \
        and disk_sha is not None and meta_sha == disk_sha
    return {"present": True, "fresh": bool(state["fresh"]),
            "mismatches": list(state["mismatches"]), "pack": pack,
            "in_universe": rel_n in universe,
            "file_sha256_bound": bool(bound),
            "test_functions": test_functions}


def ledger_fingerprint(project_root) -> str:
    """账本绑定指纹（B07b 派生缓存绑定单源；窄修改廉价指针摘要）：指针
    表（method_heads/script_heads 的 identity→key，key 含行事实内容）与
    heads meta（臂状态/测试面/目标宇宙/可插桩面）的排序稳定 sha256。
    任一记录重写（key 变）、臂状态变、目标宇宙/可插桩面漂移即变——派生
    缓存读回比对不匹配即按未命中回退（宁 miss 不假过滤）。不内嵌
    R+M+T 读门状态（零 `record_mismatches`/零整库失配评估，缓存查询
    廉价可每文件调用）；R+M+T 新鲜由 `freshness_state` 单次承担（消费
    方解析链显式透传，见 mutation/prefilter `resolve_coverage_for_prefilter`）。"""
    from godot_qa_toolkit.digest import canonical_sha256

    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root) or {}
    return canonical_sha256({
        "method_heads": heads.get("method_heads") or {},
        "script_heads": heads.get("script_heads") or {},
        "meta": heads.get("meta") or {},
        "target_files": heads.get("target_files") or [],
        "instrumentable_lines": heads.get("instrumentable_lines") or {},
    })


def _verdict_test_records(root: str, prefix_res) -> list:
    return [r for r in ls.current_records(root, lane=ls.LANE_TEST)
            if r.get("arm") == ls.ARM_GUT and r.get("source") == ls.PROBE_SOURCE
            and _in_prefix(_record_script_res(r), prefix_res)]


def _red_entry_of(rec: dict, registry: dict) -> "tuple[str, list]":
    from godot_qa_toolkit.test_identity import resolve_script, split_script_test

    ident = str(rec.get("identity"))
    script = resolve_script(rec.get("verdict_script") or rec.get("script"), ident, registry)
    name = split_script_test(ident)[1]
    cls = rec.get("classification") or "new"
    return ident, [cls, script, name]


def _scripts_by_name(root: str) -> dict:
    """`tests/` 下脚本裸名 → `res://` 路径排序表（与 `test_scripts_by_name` 同口径）。"""
    out: dict = {}
    tests = Path(root) / "tests"
    if tests.is_dir():
        for gd in sorted(tests.rglob("*.gd")):
            rel = gd.relative_to(root).as_posix()
            out.setdefault(gd.name, set()).add("res://" + rel)
    return {k: sorted(v) for k, v in sorted(out.items())}


def verdict_facts(project_root, *, tests_glob=None) -> dict:
    """当前指针 GUT `lane="test"` 记录判定事实 + `records_state` 新鲜度（只读不抛）。"""
    from godot_qa_toolkit.attrmap import ledger_gate
    from godot_qa_toolkit.test_identity import basename_registry

    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    state = ledger_gate.records_state(root)
    prefix = _tests_glob_prefix(tests_glob)
    registry = basename_registry(_of(_of(heads, "meta"), "tests_face"))
    idents: list = []
    red_entries: dict = {}
    red_pairs: set = set()
    for rec in _verdict_test_records(root, prefix):
        ident = str(rec.get("identity"))
        idents.append(ident)
        if rec.get("verdict") != "red":
            continue
        ident_key, entry = _red_entry_of(rec, registry)
        red_entries[ident_key] = entry
        red_pairs.add((entry[1], entry[2]))
    return {
        "fresh": bool(state["fresh"]), "mismatches": list(state["mismatches"]),
        "red_entries": {k: red_entries[k] for k in sorted(red_entries)},
        "identities": sorted(set(idents)), "scripts_by_name": _scripts_by_name(root),
        "reds": [[s, n] for s, n in sorted(red_pairs)],
    }


def _group_red_by_script(red_pairs) -> dict:
    by_script: dict = {}
    for script, name in sorted(red_pairs):
        by_script.setdefault(_as_res_path(script), []).append(str(name))
    return {k: by_script[k] for k in sorted(by_script)}


def _synthesize_tail(red_pairs) -> str:
    """合成 GUT 输出形态 tail（与 `verdict_source` 既有字节格式一致）。"""
    by_script = _group_red_by_script(red_pairs)
    lines: list = []
    for script, names in by_script.items():
        lines.append(script)
        for name in names:
            lines.extend((f"* {name}", f"[Failed] {name}"))
    lines.append("Run Summary")
    for names in by_script.values():
        for name in names:
            lines.extend((f"- {name}", f"[Failed] {name}"))
    return "\n".join(lines) + "\n"


def _baseline_fail_msg(heads, state: dict) -> str:
    if heads is None:
        return "baseline_source=map: ledger heads missing (no ledger)"
    parts = [f"{m.get('identity')}:{m.get('reason')}:{m.get('file')}"
             for m in (state.get("mismatches") or ())]
    return "baseline_source=map: ledger records are not fresh (" + "; ".join(parts) + ")"


def _baseline_error(heads, state: dict):
    from godot_qa_toolkit.map_errors import BaselineSourceError

    err = BaselineSourceError(_baseline_fail_msg(heads, state))
    err.mismatches = list(state.get("mismatches") or ())
    err.stale_records = list(state.get("stale_records") or ())
    return err


def _snapshot_entry(pairs: set) -> dict:
    return {"rc": (1 if pairs else 0), "tail": _synthesize_tail(pairs),
            "elapsed": 0.0, "source": "map",
            "red_names": sorted(n for _s, n in pairs), "red_pairs": sorted(pairs)}


def verdict_baseline_snapshots(files, project_root, tests_glob=None, select_mode="full") -> "tuple[dict, dict]":
    """账本判定 → `(baselines, {})`（同 `map_baseline_snapshots`）；不新鲜抛 `BaselineSourceError`。"""
    from godot_qa_toolkit.attrmap import ledger_gate

    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    state = ledger_gate.records_state(root)
    if heads is None or not state["fresh"]:
        raise _baseline_error(heads, state)
    facts = verdict_facts(root, tests_glob=tests_glob)
    pairs = {(v[1], v[2]) for v in facts["red_entries"].values()}
    key = tests_glob if tests_glob is not None else None
    return {key: _snapshot_entry(pairs)}, {}


_RECORD_PUBLIC_KEYS = ("identity", "lane", "arm", "script", "feature_key",
                       "feature_path", "verdict", "classification",
                       "verdict_script", "duration_s", "key")


def _trim_record(rec: dict) -> dict:
    out = {k: rec.get(k) for k in _RECORD_PUBLIC_KEYS}
    out["lines"] = {k: list(v) for k, v in _of(rec, "lines").items()}
    out["functions"] = list(rec.get("functions") or ())
    return out


def _record_matches(rec: dict, identity, rel_n) -> bool:
    if identity is not None and str(rec.get("identity")) != str(identity):
        return False
    if rel_n is not None and not _of(rec, "lines").get(rel_n):
        return False
    return True


def record_query(project_root, identity=None, *, file_rel=None) -> dict:
    """当前指针记录裁剪查询：`{records: [...], count}`（不含 `env_subkey`/`input_files`）。"""
    root = str(Path(project_root).resolve())
    rel_n = _normalize_rel_arg(root, file_rel) if file_rel is not None else None
    rows = [_trim_record(r) for r in ls.current_records(root)
            if _record_matches(r, identity, rel_n)]
    rows.sort(key=lambda r: str(r["identity"]))
    return {"records": rows, "count": len(rows)}


def file_identities_of(project_root) -> dict:
    """`heads.file_identities` 浅拷贝（无账本 `{}`）。"""
    return ls.file_identities_map(str(Path(project_root).resolve()))


def target_universe(project_root) -> "list[str]":
    """`heads.target_files` 归一 rel 排序表（无账本 `[]`）。"""
    heads = ls.read_heads(str(Path(project_root).resolve()))
    return sorted({str(r).removeprefix("res://") for r in _seq(heads, "target_files")})


def instrumentable_lines_of(project_root, rel) -> "list[int]":
    """`heads.instrumentable_lines[rel]` 排序行号表（无账本/未登记 `[]`）。"""
    root = str(Path(project_root).resolve())
    rel_n = _normalize_rel_arg(root, rel)
    heads = ls.read_heads(root)
    raw = _of(heads, "instrumentable_lines").get(rel_n) or ()
    return sorted({int(v) for v in raw})


def execution_evidence(project_root) -> dict:
    """臂执行证据 `{arms_valid, probes_fired, gut_state, gherkin_state}`（源 `heads.meta.arms_state`）。"""
    from godot_qa_toolkit.map_facts import arms_valid

    heads = ls.read_heads(str(Path(project_root).resolve()))
    states = _of(_of(heads, "meta"), "arms_state")
    gut = states.get(ls.ARM_GUT)
    gh = states.get(ls.ARM_GHERKIN)
    return {"arms_valid": bool(arms_valid(states)),
            "probes_fired": (gut or {}).get("probes_fired"),
            "gut_state": dict(gut) if isinstance(gut, dict) else None,
            "gherkin_state": dict(gh) if isinstance(gh, dict) else None}


def _absorb_ghit(rec: dict, hit: list, acc: dict) -> None:
    acc["lines"].update(hit)
    token = rec.get("identity")
    if rec.get("lane") == ls.LANE_SCRIPT:
        token = _record_script_res(rec)
    acc["idents"].add(str(token))
    key = _feature_key_of_record(rec)
    if key:
        acc["keys"].add(key)


def _gherkin_face_scan(root: str, rel_n: str) -> dict:
    acc = {"has_edges": False, "lines": set(), "idents": set(), "keys": set()}
    for rec in ls.current_records(root, arm=ls.ARM_GHERKIN):
        by_rel = _of(rec, "lines")
        if any(by_rel.values()):
            acc["has_edges"] = True
        hit = [int(v) for v in (by_rel.get(rel_n) or ())]
        if hit:
            _absorb_ghit(rec, hit, acc)
    return acc


def _gherkin_unavailable(gh_state: dict) -> dict:
    state = gh_state.get("state")
    return {"unavailable": True, "state": state,
            "invalid_reason": gh_state.get("invalid_reason"), "lines": [], "feature_keys": [],
            "consumption": ("not disclosed: invalid gherkin arm edges "
                            "are not truth (state=%s)" % (state,))}


def gherkin_face_for(project_root, rel) -> "dict | None":
    """目标文件 Gherkin 命中披露（同 `gherkin_disclosure` 键形；源账本 Gherkin 记录与臂状态）。"""
    root = str(Path(project_root).resolve())
    rel_n = _normalize_rel_arg(root, rel)
    heads = ls.read_heads(root)
    if heads is None:
        return None
    acc = _gherkin_face_scan(root, rel_n)
    if not acc["has_edges"]:
        return None
    gh_state = _of(_of(heads, "meta"), "arms_state").get(ls.ARM_GHERKIN) or {}
    if gh_state.get("state") != "valid":
        return _gherkin_unavailable(gh_state)
    if not acc["lines"]:
        return None
    return {
        "lines": sorted(acc["lines"]), "feature_keys": sorted(acc["keys"]),
        "identities": len(acc["idents"]),
        "consumption": ("disclosed_only: gherkin scenario identities "
                        "are not executable test faces in the GUT-only "
                        "mutation model; selection/coverage stay "
                        "gut_full-based"),
    }
