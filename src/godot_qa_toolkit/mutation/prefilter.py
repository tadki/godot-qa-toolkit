"""mutation coverage 前置过滤执行链（SEE-1771 H2 → SEE-1840 B07b 账本口径）。

apply_coverage_prefilter 的唯一生产消费方是 mutation（planner/executor
共用）。B07b 起解析链改接统一账本公开接口：

- 行事实与选面推导走 `ledger_query.select_face_covered_lines` 单源
  （与 `measure coverage`/`measure risk` 三入口同一实体，零第二份）；
- `/2` 派生缓存绑定包改绑**账本指纹**（`ledger_entry.ledger_fingerprint`：
  账本读门组装单源的排序稳定 sha256，任一记录/目标/环境漂移即变）——
  读回身份或新鲜校验任一层不匹配即按未命中回退不过滤（宁 miss 不假
  过滤）；
- 账本读取只经 `attrmap.ledger_entry` 公开门面（惰性 importlib 适配形态，
  不在 `attrmap` 之外 import `ledger_store`/`ledger_key`、不直读
  `.qa-cache/ledger-v1/`）；
- 缓存条目 IO 复用 coverlink 基座原语（`save_coverage`/`load_projection_raw`
  的基础 provenance 校验）；旧图投影入口（`project_coverage_from_map`/
  `map_fp_for_doc`）不再是生产调用方（coverlink 处置见 B07b）；
- `apply_coverage_prefilter` 信封、「宁多跑不假过滤」回退语义与
  `MAP_PATH_UNRESOLVED`/`MAP_PATH_METADATA_INCONSISTENT` 哨兵兼容不变。
"""
from __future__ import annotations

import sys
from pathlib import Path

from godot_qa_toolkit.coverlink import (MAP_PATH_METADATA_INCONSISTENT,
                         MAP_PATH_UNRESOLVED, PROJECTION_SOURCE_LEDGER,
                         load_projection_entry, save_coverage)
from godot_qa_toolkit.digest import sha256_file
from godot_qa_toolkit.timing import project_relative

def _ledger_entry():
    """账本公开门面（惰性 importlib 适配形态：避免静态 import 造成的
    Bazel 库依赖环，运行时经测试闭包装载）。"""
    return __import__('importlib').import_module(
        'godot_qa_toolkit.attrmap.ledger_entry')  # see1819-bazel-adaptation


def _ledger_binding(project_root: str, file_path: str,
                    tests_glob: str, fingerprint: "str | None" = None,
                    freshness_state: "dict | None" = None) -> "dict | None":
    """账本口径绑定包（A05 语义在账本来源下的等价形态）：账本指纹 +
    测试面摘要 + 目标文件 sha。账本不可读 → None（绝不绑定无主缓存）。
    `fingerprint`/`freshness_state` 可传入调用方已算好的结果（一次解析
    内各至多评估一次的显式透传）；缺省自行评估（既有调用方兼容）。"""
    _le = _ledger_entry()
    if fingerprint is None:
        try:
            fingerprint = _le.ledger_fingerprint(project_root)
        except Exception:  # noqa: BLE001 — 账本读门异常 = 不落绑定（宁 miss）
            return None
    st = freshness_state if freshness_state is not None \
        else _le.freshness_state(project_root)
    if not (st.get("present") and st.get("fresh")):
        return None
    return {
        "source": PROJECTION_SOURCE_LEDGER,
        "ledger_fingerprint": fingerprint,
        "tests_glob": tests_glob,
        "target_file_sha256": sha256_file(Path(file_path).resolve()),
    }


def _ledger_binding_reject(binding: dict, project_root: str,
                           file_path: str, tests_glob: str,
                           fingerprint: str) -> "str | None":
    """账本绑定包读回校验：来源 / 账本指纹 / 测试面。任一层不匹配 =
    显式失效原因（消费侧按未命中回退不过滤，可再投影）。"""
    if binding.get("source") != PROJECTION_SOURCE_LEDGER:
        return "projection binding is not ledger-based"
    if binding.get("ledger_fingerprint") != fingerprint:
        return "projection binding stale (ledger fingerprint drift)"
    if binding.get("target_file_sha256") != sha256_file(
            Path(file_path).resolve()):
        return "projection binding stale (target changed since projection)"
    return None


def _prefilter_projection_store(
        project_root: str, file_path: str, tests_glob: str,
        binary_kind, identity: "dict | None", fingerprint: str,
        ) -> "tuple[set[int] | None, set[int] | None, str | None]":
    """prefilter 解析链 store 层：see1420-coverage/2 派生缓存条目（绑定包
    为账本口径——账本指纹/测试面/目标 sha，与当前账本全匹配才可用；A05：
    单次读取同时取 covered 与 instrumentable）。返回 (covered,
    instrumentable, 原因)；covered 非 None 而 instrumentable 为 None =
    条目有效但 face 缺失（消费侧按 instrumentable_face_missing 披露，
    不过滤）。"""
    raw, why = load_projection_entry(
        project_root, file_path, tests_glob, binary_kind, identity)
    if raw is None:
        return None, None, why
    binding = raw.get("projection")
    if not isinstance(binding, dict):
        return None, None, "coverage cache lacks projection binding"
    reason = _ledger_binding_reject(binding, project_root, file_path,
                                    tests_glob, fingerprint)
    if reason is not None:
        return None, None, reason
    lines = raw.get("covered_lines")
    if not isinstance(lines, list):
        return None, None, "coverage cache malformed (covered_lines missing)"
    cov = {int(l) for l in lines if isinstance(l, (int, float))}
    inst = {int(l) for l in raw.get("instrumentable_lines") or []
            if isinstance(l, (int, float))}
    if not inst:
        return cov, None, "instrumentable face unavailable"
    return cov, inst, None


def _prefilter_live_projection(
        project_root: str, file_path: str, tests_glob: str,
        scripts: "list[str] | set[str] | None", binary_kind,
        identity: "dict | None", fingerprint: str,
        freshness_state: "dict | None" = None,
        ) -> "tuple[set[int] | None, set[int] | None, str | None]":
    """prefilter 解析链 live 层：账本行事实按选面求覆盖（scripts = 本次
    tests_glob 承载的测试脚本集；零第二次插桩/零 GUT），走
    `select_face_covered_lines` 单源，成功后落盘为账本绑定口径的 /2 条目
    供后续复用。`freshness_state` 可传入调用方已算好的统一新鲜度（一次
    解析内至多评估一次的显式透传）；缺省自行评估。返回 (covered,
    instrumentable, 失败原因)。"""
    if not scripts:
        return None, None, "selection scripts unknown for live projection"
    _le = _ledger_entry()
    st = freshness_state if freshness_state is not None \
        else _le.freshness_state(project_root)
    if not st.get("present"):
        return None, None, "no attribution map for live projection"
    rel = project_relative(str(Path(project_root).resolve()),
                           str(Path(file_path).resolve()))
    res = _le.select_face_covered_lines(project_root, rel,
                                        tests_glob=tests_glob,
                                        scripts=scripts)
    if res["stale"]:
        # P6/宁多跑不假过滤：覆盖该 rel 的记录任一过期 → 回退不过滤
        # （旧口径的图过期拒绝门在账本口径下的等价形态）。
        return None, None, "ledger records stale for live projection"
    if not res["scripts"]:
        # selected 脚本与账本行事实面无交集 → 归属不可判定 → 回退
        # （旧口径的 identity mismatch 拒绝门在账本口径下的等价形态）。
        return None, None, ("selection scripts not in ledger facts face "
                            "for live projection")
    covered = set(res["covered_lines"])
    inst = set(res["instrumentable_lines"])
    if not inst:
        # 旧口径 `map lacks instrumentable surface` 语义：无可插桩面（无论
        # covered 是否非空）= 不一致组合，回退不过滤——inst=set() 的 live
        # 包会把全部位点判成不可归属，绝不允许以 projection_live 出场。
        return None, None, "map lacks instrumentable surface"
    binding = _ledger_binding(project_root, file_path, tests_glob,
                              fingerprint=fingerprint,
                              freshness_state=st)
    if binding is None:
        if not covered:
            # 失败语义 + 空覆盖：现场包不完整（调用方只判 cov 非 None，
            # 带 why 的非 None 空 cov 会被当成有效 live 包把可插桩位点
            # 全部滤掉）——宁 miss 不假过滤；无主缓存也不得落。
            return None, None, \
                "ledger binding unavailable for live projection"
        # 覆盖包完整可用（covered/inst 均非空、记录未过期）：绑定不可用
        # 只挡缓存落盘（未绑定成功的账本数据不得落缓存），不丢现场结果。
        return covered, inst, None
    saved = save_coverage(
        covered, len(inst), project_root, file_path, tests_glob,
        binary_kind=binary_kind, instrumentable_lines=inst,
        identity=identity, projection=binding)
    if not saved:
        # 写缓存只是 best-effort 复用加速：写失败不回滚已算对的现场结果。
        pass
    return covered, inst, None


def apply_coverage_prefilter(executed, file_path, project_root, tests_glob,
                             tests_scripts, binary_kind, identity,
                             reuse_coverage, disclosures,
                             map_path=MAP_PATH_UNRESOLVED):
    """A07（SEE-1594 S3）：mutation coverage 前置过滤的**单一应用 helper**
    （planner/executor 共用，禁止复制后再分叉）。

    语义单点：reuse 关断即全量；解析链经 resolve_coverage_for_prefilter；
    miss = stderr 告警 + 不过滤（宁多跑不假阴性），disclosures 只在提供时
    写入；D3 锚 = uncovered ∈ instrumentable ∧ ∉ covered——不可插桩行上的
    位点留在执行面。返回 (uncovered, pool)。"""
    if not reuse_coverage:
        return [], executed
    cov, inst, reason, source = resolve_coverage_for_prefilter(
        project_root, file_path, tests_glob, scripts=tests_scripts,
        binary_kind=binary_kind, identity=identity, map_path=map_path)
    if cov is None or inst is None:
        print(f"mutation: coverage store miss ({reason}) for {file_path} "
              f"— running unfiltered", file=sys.stderr)
        if disclosures is not None:
            disclosures["coverage_prefilter"] = source or "store_miss"
        return [], executed
    if disclosures is not None:
        disclosures["coverage_prefilter"] = source
    # SEE-1691 §SPEC-001：cov/inst 的键是语句起始行（块入口探针展开）——
    # 续行位点按折叠行对账；不可归属行保持恒等（D3 锚：留在执行面）。
    from godot_qa_toolkit.mutation.sitefold import fold_for_file
    folded, _unattributed = fold_for_file(
        project_root, project_relative(project_root, file_path),
        [m.line for m in executed])

    def _fl(m):
        return folded.get(m.line, m.line)
    uncovered = [m for m in executed
                 if _fl(m) not in cov and _fl(m) in inst]
    pool = [m for m in executed
            if _fl(m) in cov or _fl(m) not in inst]
    return uncovered, pool


def prefilter_resolve_map(project_root, map_path, reasons,
                          freshness_state: "dict | None" = None) -> tuple:
    """map_path 三态解析（A06/S2.1，B07b 兼容保留）：未传哨兵 → 账本在场
    判定；显式 None → 显式跳过并披露（绝不重猜默认 map）；路径 → 原样
    透传。`freshness_state` 可传入调用方已算好的统一新鲜度（一次解析内
    至多评估一次的显式透传）；缺省自行评估。返回 (resolved, doc_or_None)
    ——B07b 起第二元恒 None（行事实来源是账本，不再有整图 doc；
    `map_path` 仅作 selection 元数据透传，不再用于装载旧图）。"""
    root = str(Path(project_root).resolve())
    resolved: "str | None" = None
    if map_path is MAP_PATH_METADATA_INCONSISTENT:
        resolved = None
        reasons.append("selection metadata inconsistent: source="
                       "runtime_mapping without resolved map path — "
                       "map-derived coverage prefilter skipped")
    elif map_path is MAP_PATH_UNRESOLVED or map_path:
        _le = _ledger_entry()
        st = freshness_state if freshness_state is not None \
            else _le.freshness_state(root)
        if not st.get("present"):
            resolved = None if map_path is MAP_PATH_UNRESOLVED else map_path
            reasons.append("no attribution map for projection: ledger "
                           "heads missing (run `gqt measure map-update` "
                           "to build)")
        else:
            resolved = map_path if map_path not in (
                MAP_PATH_UNRESOLVED, MAP_PATH_METADATA_INCONSISTENT) else None
    else:
        resolved = None
        reasons.append("selection resolved no attribution map (explicit "
                       "--tests override) — map-derived coverage prefilter "
                       "skipped")
    return resolved, None


def resolve_coverage_for_prefilter(
        project_root: str, file_path: str, tests_glob: str | None,
        scripts: "list[str] | set[str] | None" = None,
        binary_kind=None, identity: dict | None = None,
        map_path: "str | None | object" = MAP_PATH_UNRESOLVED,
        ) -> tuple[set[int] | None, set[int] | None, str | None, str | None]:
    """mutation prefilter 统一解析链（SEE-1587 消费面单一出处；B07b
    账本口径）。

    1. `projection_store`——`see1420-coverage/2` 派生缓存（账本绑定口径）；
    2. `projection_live`——账本行事实按选面求覆盖（`select_face_covered_lines`
       单源；零二次插桩/零 GUT），成功后落盘为账本绑定口径的 /2 条目。
    任一层失败都继续下沉，失败原因逐层保留；全部不可用 →
    (None, None, 原因, state)，调用方回退不过滤（宁多跑不假过滤）。
    身份或新鲜校验（账本指纹）任一层不匹配 = 未命中回退。一次解析内
    fingerprint 与 freshness_state（全量新鲜度评估）各至多计算一次
    （显式参数向下透传，无模块级缓存）。"""
    if tests_glob is None:
        return None, None, "no tests_glob (full-face audit)", "store_miss"

    reasons: list[str] = []
    _le = _ledger_entry()
    try:
        st = _le.freshness_state(project_root)
    except Exception as e:  # noqa: BLE001 — 账本读门异常按不可用下沉
        reasons.append(f"ledger freshness unavailable: {e}")
        return None, None, "; ".join(reasons) or "coverage unavailable", \
            "store_miss"
    resolved, _doc = prefilter_resolve_map(project_root, map_path, reasons,
                                           freshness_state=st)
    try:
        fingerprint = _le.ledger_fingerprint(project_root)
    except Exception as e:  # noqa: BLE001 — 账本读门异常按不可用下沉
        reasons.append(f"ledger fingerprint unavailable: {e}")
        return None, None, "; ".join(reasons) or "coverage unavailable", \
            "store_miss"
    proj_cov, proj_inst, proj_why = _prefilter_projection_store(
        project_root, file_path, tests_glob, binary_kind, identity,
        fingerprint)
    if proj_cov is not None and proj_inst is not None:
        return proj_cov, proj_inst, None, "projection_store"
    if proj_why:
        reasons.append(f"projection store: {proj_why}")
    live_cov, live_inst, live_why = _prefilter_live_projection(
        project_root, file_path, tests_glob, scripts, binary_kind, identity,
        fingerprint, freshness_state=st)
    # 契约兜底：只有 live_why is None 且返回包完整可用才允许以
    # projection_live 出场（带非空失败语义的非 None cov 一律按 miss 下沉，
    # 宁多跑不假过滤）。
    if live_cov is not None and live_why is None:
        return live_cov, live_inst, None, "projection_live"
    if live_why:
        reasons.append(f"live projection: {live_why}")
    saw_cov = proj_cov is not None
    state = "instrumentable_face_missing" if saw_cov else "store_miss"
    return None, None, "; ".join(reasons) or "coverage unavailable", state
