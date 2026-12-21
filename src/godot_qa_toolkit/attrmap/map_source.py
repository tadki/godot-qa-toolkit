"""归属地图域：地图状态/访问/新鲜度/建图与续新执行（SEE-1771 r5）。

truth_select 的地图半区（schema、装载、锁、台账、建图腿、增量腿、
守恒校验、新鲜度哈希、臂可用谓词、诊断吸收）自 mutation 迁入本模块；
mutation 侧只留选面消费。对外公开：load_map / map_path / mode / ledger /
arms_valid / current_report_recipe_hash / map_preview_state /
current_tests_face / test_scripts_by_name / tests_for_target /
gherkin_disclosure 与错误类型；内部子模块不对其他域暴露。
"""

from __future__ import annotations

import json
import os
import sys
import time
from functools import lru_cache
from pathlib import Path

from ..digest import sha256_file
from ..map_errors import MapContractError, MapLockWaitTimeoutError


SCHEMA_VERSION = "test-attribution/7"

ENV_MODE = "GQT_ATTRIBUTION_MAP_MODE"   # "auto"（默认）| "off"

DEFAULT_MAP_REL = ".qa-cache/attribution-map.json"


_LEDGER: list[dict] = []
_INCREMENTED: set[tuple[str, str]] = set()
_REGENERATED: set[str] = set()


def mode() -> str:
    return (os.environ.get(ENV_MODE) or "auto").strip().lower()

def ledger() -> dict:
    """自动更新/回退台账（mutation summary 的 attribution 块唯一出处）。"""
    return {"events": list(_LEDGER),
            "wall_s_total": round(sum(e.get("wall_s", 0.0)
                                      for e in _LEDGER), 3)}

def reset_ledger() -> None:
    _LEDGER.clear()
    _INCREMENTED.clear()
    _REGENERATED.clear()

def _record(event: dict) -> None:
    _LEDGER.append(event)


_REFRESH_LOCK_DEPTH: "dict[tuple[str, int], int]" = {}



def _refresh_lock(path: str, wait_timeout_s: "float | None" = None,
                  wait_source: str = ""):
    """映射刷新串行化：同目录 `<map>.lock` 上的 flock（进程死自动释放）。

    C3-R14：进程内可重入——refresh 全程持锁后，其续新腿（ensure_map 的
    锁内段）在同进程再取同一把锁会自阻塞；flock 跨 fd 同进程也互斥，故
    以 resolved 键维护深度计数，重入直接放行（仍是同一把 OS 级锁串行化
    跨进程并发）。

    SEE-1720 §SPEC-003：``wait_timeout_s`` 给定时等锁有上限（LOCK_NB 轮询，
    超限抛具名 :class:`MapLockWaitTimeoutError`——要么等，要么具名失败，
    绝不无锁继续）；``None``（缺省）保持既有无限等待语义（直接调用点
    兼容；refresh 入口按动态推导传入）。

    fcntl 不可用平台（原生 Windows）降级为无锁（唯一 tmp + 原子 rename 仍
    防半写；并发合并语义由调用方双检 + 校验兜底并披露）。"""
    import contextlib

    @contextlib.contextmanager
    def _cm():
        if fcntl is None:
            yield False
            return
        import threading as _threading

        key = (str(Path(path).resolve()) + ".lock",
               _threading.get_ident())
        if _REFRESH_LOCK_DEPTH.get(key, 0) > 0:
            _REFRESH_LOCK_DEPTH[key] += 1
            try:
                yield True
            finally:
                _REFRESH_LOCK_DEPTH[key] -= 1
            return
        lock_path = path + ".lock"
        try:
            Path(lock_path).parent.mkdir(parents=True, exist_ok=True)
            lf = open(lock_path, "a+")
        except OSError:
            # 假 root / 只读挂载等锁文件不可落盘形态 → 降级无锁（与
            # fcntl 缺失同语义：唯一 tmp + 原子 rename 仍防半写）。
            yield False
            return
        try:
            if wait_timeout_s is None:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            else:
                _flock_with_deadline(lf, wait_timeout_s, wait_source)
            _REFRESH_LOCK_DEPTH[key] = 1
            yield True
        finally:
            _REFRESH_LOCK_DEPTH[key] = 0
            try:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
            finally:
                lf.close()
    return _cm()

def _flock_with_deadline(lf, wait_timeout_s: float,
                         wait_source: str = "") -> None:
    """LOCK_EX 的有界等待：LOCK_NB 轮询（间隔与槽位闸一致），超限具名
    MapLockWaitTimeoutError（fd 由调用方 finally 关闭）。"""
    deadline = time.monotonic() + wait_timeout_s
    while True:
        try:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise MapLockWaitTimeoutError(
                    f"map lock wait exceeded {wait_timeout_s}s on "
                    f"{lf.name} — another renewal holds the lock "
                    f"(named failure, never proceeding without the lock)",
                    cap_s=wait_timeout_s,
                    # L-1：来源如实透传（推导值不得谎报为显式参数）
                    source=wait_source
                    or f"parameter wait_timeout_s={wait_timeout_s}") \
                    from None
            time.sleep(0.05)


ENV_MAP_LOCK_WAIT_TIMEOUT_S = "GQT_MAP_LOCK_WAIT_TIMEOUT_S"

_MAP_LOCK_WAIT_FLOOR_S = 60

_MAP_LOCK_WAIT_SCALE = 4


def resolve_map_lock_wait_s(timeout_s: "int | float") -> "tuple[int, str]":
    """地图锁等待上限 (秒, 来源)：显式 env 优先，否则按规模推导
    max(60, 4×腿超时)——与等槽同一推导口径（D-002 动态值）。"""
    raw = os.environ.get(ENV_MAP_LOCK_WAIT_TIMEOUT_S, "").strip()
    if raw:
        try:
            v = int(raw)
            return max(1, v), (
                f"explicit env {ENV_MAP_LOCK_WAIT_TIMEOUT_S}={raw}")
        except ValueError:
            pass
    derived = max(_MAP_LOCK_WAIT_FLOOR_S,
                  _MAP_LOCK_WAIT_SCALE * int(timeout_s))
    return derived, (f"derived: max({_MAP_LOCK_WAIT_FLOOR_S}, "
                     f"{_MAP_LOCK_WAIT_SCALE}×timeout_s={int(timeout_s)})")


try:
    import fcntl
except ImportError:  # pragma: no cover - 原生 Windows 降级
    fcntl = None



def map_path(project_root: str | Path) -> str | None:
    """约定默认位置（§SPEC-036/定案 20：项目唯一一份 map，位置只由代码
    决定）；不存在返回 None。"""
    default = Path(project_root) / DEFAULT_MAP_REL
    return str(default) if default.is_file() else None

def default_map_path(project_root: str | Path) -> str:
    return str(Path(project_root) / DEFAULT_MAP_REL)

def _unique_tmp(path: str) -> str:
    """同目录唯一临时文件（防并发共用同一 tmp 互相覆盖）。"""
    import tempfile
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".attr-map.", suffix=".tmp")
    os.close(fd)
    return tmp

def _script_names(doc: dict) -> set[str]:
    arm = (doc.get("arms") or {}).get("gut_full") or {}
    return {i.split("::", 1)[0]
            for i in (arm.get("test_to_files") or {})}


def intolerance_declaration_draft(new_pairs: list) -> dict:
    """SEE-1667 §SPEC-016(4)（Owner 判据）：文档形态的 --intolerant-tests
    声明草稿——顶层 tests/coverage_limitations（与 contract.md、装载器
    orchestrator._parse_intolerant_config 的行形 name/reason/script 同构）。
    原样落盘再经 --intolerant-tests 传回即装载通过（修前两处中断草稿都是
    裸列表且行形含 "test" 键，装载器按「must be an object」/缺 name 拒）。
    唯一草稿构造出处：全量建图腿与增量刷新腿两条中断路径共用——经
    `_intolerance_draft_annex` 格式化后分别附加（全量建图腿由
    `_intolerance_annex` 融合；增量刷新腿 `validate_refresh` 直用
    `_build_gate_fail_reason` 缺省形态）——两条路径各恰一份草稿 +
    三处置选项。"""
    return {
        "tests": [{"script": p.split("::", 1)[0],
                   "name": p.split("::", 1)[1],
                   "reason": "suspected_instrumentation_intolerance: "
                             "passes uninstrumented baseline, fails "
                             "instrumented run — confirm to exempt or "
                             "investigate instrumentation"}
                  for p in new_pairs],
        "coverage_limitations": [],
    }

def _intolerance_draft_annex(new_pairs: list) -> str:
    """共用的「分类 + 证据 + 三处置选项」中断消息后缀（SEE-1667
    §SPEC-016(4)：全量建图腿经 `_intolerance_annex`、增量刷新腿
    `validate_refresh` 直用 `_build_gate_fail_reason`，两条路径各恰一份）。
    SEE-1717 §SPEC-017：文案首行精简（只报计数与首对），声明草稿不再
    内联 JSON——草稿经 `intolerance_declaration_draft(new_pairs)` 程序化
    构造或 arms 侧证据文件获得，内容与装载器形态不变。"""
    top1 = new_pairs[0] if new_pairs else ""
    return (" | classification=suspected_instrumentation_intolerance "
            f"({len(new_pairs)} pair(s); top-1: {top1})"
            " | evidence: passes uninstrumented baseline, fails "
            "instrumented run | declaration draft: not inlined — build via "
            "truth_select.intolerance_declaration_draft(pairs) or the "
            "arms-side draft file | options: (a) confirm intolerance — "
            "save draft and rerun with --intolerant-tests; (b) "
            "investigate instrumentation defect; (c) explicit partial "
            "continue — GQT_MEASUREMENT_EXPLICIT_PARTIAL_CONTINUE=1")

def _intolerance_annex(gate: str, report_data: dict) -> str:
    """§SPEC-PREFLIGHT×PLANFIRST steer：new-failure 中断报告——从
    measurement report 原始 gut_full 臂提取新增失败，经共用格式化函数
    `_intolerance_draft_annex` 附加分类、证据、声明草稿与三处置选项。"""
    if "new failures" not in gate:
        return gate
    arms = report_data.get("arms") or []
    newp = ((arms[0].get("test_failures") or {}).get("new_pairs")
            if arms and isinstance(arms[0], dict) else None) or []
    if not newp:
        return gate
    return gate + _intolerance_draft_annex(newp)

_GATE_EVIDENCE_KEYS = ("new_pairs", "baseline_absorbed", "shard_timeouts",
                       "unattributed_shards", "launch_failures")

def _gate_evidence_summary(gut: dict) -> str:
    """§SPEC-PLANFIRST：细分原因的证据摘要（invalid_evidence 各键）。"""
    ev = gut.get("invalid_evidence") or {}
    parts = []
    for k in _GATE_EVIDENCE_KEYS:
        v = ev.get(k)
        if v is not None and v != []:
            parts.append(f"{k}={v}")
    if not parts:
        return ""
    return " — evidence: " + "; ".join(parts)

def _persist_intolerance_draft(root: str, after: dict) -> "str | None":
    """SEE-1717 M-1：续新/建图中断路径的可保存草稿——写入
    `.qa-cache/gqt-intolerance-draft.json` 并补自含忽略（git status 保持
    空，首次触达项目不污染）。无新增失败对返回 None。"""
    arms = after.get("arms") or {}
    if isinstance(arms, list):
        # orchestrator 报告形（arms 为 list）：取 gut_full 臂投影。
        arms = next((a for a in arms if isinstance(a, dict)
                     and a.get("arm") == "gut_full"), {})
    newp = ((arms.get("gut_full") or arms).get("test_failures") or {}).get(
        "new_pairs") or []
    if not newp:
        return None
    try:
        qa = Path(root) / ".qa-cache"
        qa.mkdir(parents=True, exist_ok=True)
        draft_path = qa / "gqt-intolerance-draft.json"
        _ensure_map_dir_self_ignored(str(draft_path))
        draft_path.write_text(
            json.dumps(intolerance_declaration_draft(newp),
                       ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        # 草稿落盘失败不阻断中断路径（伪 root/只读树）：回退精简行。
        return None
    return str(draft_path)

def _build_gate_fail_reason(doc: dict, *, annex: bool = True) -> str | None:
    """S6.3 构建侧臂可用门（§SPEC-060a）：生成/增量的产物要求 gut_full
    臂 state==valid——方案 A 后基线吸收使 state 成为「既有失败已吸收、
    零新增」的权威判据；新增失败仍 invalid → 拒绝交付该产物。

    annex=True（缺省）时消息经共用格式化函数携带文档形态草稿与三处置
    选项（增量刷新腿 `validate_refresh` 直用此缺省）；全量建图腿传
    annex=False 由 `_intolerance_annex` 融合后单点附加（复核第四批
    目标1：两条路径各恰一份）。

    消费侧 `arms_valid`（执行完整性证据）保持原语义不动——SEE-1587 D3
    回归防护与旧产物可用性不因本门收紧。"""
    states = doc.get("arms_state") or {}
    if not arms_valid(states):
        return "no execution evidence (arms_valid)"
    gut = states.get("gut_full") or {}
    if gut.get("state") != "valid":
        reason = gut.get("invalid_reason")
        base = (f"gut_full arm invalid (state={gut.get('state')!r}, "
                f"reason={reason!r})")
        base += _gate_evidence_summary(gut)
        if reason == "new_failures":
            base += " — new failures gate the build (§SPEC-060a)"
        # §SPEC-PREFLIGHT×PLANFIRST：新增失败归类疑似插桩不耐受——经共用
        # 格式化函数附加分类、证据、文档形态草稿与三处置选项（SEE-1667
        # §SPEC-016(4) 复核第四批目标1：增量刷新腿的中断消息与全量建图腿
        # 各带恰一份草稿 + 处置选项）。全量建图腿传 annex=False，由
        # `_intolerance_annex` 融合后单点附加。
        arms = doc.get("arms") or {}
        newp = ((arms.get("gut_full") or {}).get("test_failures")
                or {}).get("new_pairs") or []
        if newp and "new_failures" in base and annex:
            base += _intolerance_draft_annex(newp)
        return base
    return None


def _segment_exempt_from_refresh(segment: str, rerun: set[str],
                                 dropped: set[str],
                                 drop_bases: set[str]) -> bool:
    """守恒豁免按身份形态分口径（C3-R24/N1，决策 16）：rerun 是「选哪些
    脚本来跑」入口——basename 口径豁免（`-gselect` 同名一起执行，两形态
    同豁免）；dropped 是删除面——规范 res:// 身份按**完整路径**精确豁免
    （同名 basename 豁免会掩盖幸存者丢失），升级过渡裸 basename 身份
    按 basename 豁免（幸存者由合并侧保留 + 判定表改写/披露）。"""
    if segment in rerun or segment in dropped:
        return True
    base = Path(segment).name
    if base in rerun:
        return True
    if segment.startswith("res://"):
        return segment[len("res://"):] in dropped
    return base in drop_bases

def validate_refresh(before: dict, after: dict) -> None:
    """刷新产物守恒校验：失效即 fail-loud（不得静默交付失真映射）。

    允许变化的边：rerun_scripts（整体替换）与 dropped_scripts（删除，
    完整路径——C3-R24/N1）；其余测试身份必须原样保留——并发读-改-写
    导致映射失真（共享临时文件、无串行化；修复后并发刷新实测零身份
    丢失）在此显式拒绝。"""
    if after.get("schema_version") != SCHEMA_VERSION:
        raise MutationSelectionError("refresh_schema_mismatch")
    gate = _build_gate_fail_reason(after)
    if gate is not None:
        raise MutationSelectionError("refresh_arms_invalid", gate)
    inc = after.get("increment") or {}
    rerun = {str(x) for x in (inc.get("rerun_scripts") or [])}
    dropped = {str(x) for x in (inc.get("dropped_scripts") or [])}
    drop_bases = {Path(d).name for d in dropped}
    keep_before = {seg for seg in _script_names(before)
                   if not _segment_exempt_from_refresh(seg, rerun, dropped,
                                                       drop_bases)}
    missing = keep_before - _script_names(after)
    if missing:
        raise MutationSelectionError(
            "refresh_lost_identities",
            f"{sorted(missing)[:8]} (+{max(0, len(missing) - 8)} more)")


def _default_map_reuse(path: str | None) -> tuple[str | None, str | None]:
    """默认位置产物的复用决策（§SPEC-012 HIGH-2 判定唯一出处）。

    返回 (可复用路径, 重建原因)：可用 → (path, None)；不可用 →
    (None, 原因)（调用方原子重建）；缺失 → (None, None)。"""
    if path is None:
        return None, None
    try:
        load_map(path)
    except SelectionError as e:
        return None, f"default_map_unusable: {e}"
    return path, None







def _ensure_map_dir_self_ignored(map_path_str: str) -> None:
    """§SPEC-058：地图写入路径补自含忽略 `.qa-cache/.gitignore`（内容
    ``*``）——只跑建图、没跑过变异的项目不再把地图误提交进 git。

    卫生项（决策 9/24）：已存在一律不改写——既有内容即使不是 ``*``
    也原样保留，与 `mutation/shadow.ensure_qa_cache_ignored` 的
    「fail-loud + 内容不符即覆写」是有意不同的语义（地图路径零新增
    失败面）；写失败只吞 OSError、不写 stderr，地图写入绝不因这个
    卫生文件失败（`godot_gate` 同款先例）。"""
    gitignore = Path(map_path_str).parent / ".gitignore"
    try:
        if not gitignore.exists():
            gitignore.write_text("*\n", encoding="utf-8")
    except OSError:
        pass







@lru_cache(maxsize=8)
def _current_tests_face(project_root: str) -> dict[str, str]:
    """tests-face 指纹（A11 单一实现；SEE-1771 r5 本体自 coverlink 迁入）：
    tests/ 树全部 .gd 的 rel→sha256。选面路径的进程内缓存语义保留。"""
    root = Path(project_root)
    out: dict[str, str] = {}
    tests = root / "tests"
    if tests.is_dir():
        for p in sorted(tests.rglob("*.gd")):
            try:
                out[str(p.relative_to(root))] = sha256_file(p)
            except OSError:
                continue
    return out


current_tests_face = _current_tests_face


def _tests_face_drift(project_root: str, doc: dict) -> dict[str, list[str]]:
    """测试面内容漂移：返回 {changed: [...], removed: [...]}（现算，不信缓存）。"""
    base = doc.get("tests_face") or {}
    cur = _current_tests_face(str(Path(project_root).resolve()))
    changed = sorted(rel for rel, sha in cur.items()
                     if base.get(rel) != sha)
    removed = sorted(rel for rel in base if rel not in cur)
    return {"changed": changed, "removed": removed}


@lru_cache(maxsize=8)
def _fresh_recipe_hash(project_root: str) -> str | None:
    """当前树的 raw recipe hash（不含 toolchain 注入；零 godot 依赖）。

    磁盘树面（R1 两面判定的第一面）。C3-R22（D3/QA-R2）：`build_recipe`
    的 `toolchain` 版本字典（godot_version 随 `GQT_GODOT_BIN` 有无变化）
    此前一并进哈希——pristine 面随环境漂移、无 bin 环境被判结构性失配
    强制 full；现从哈希基中剔除 toolchain（pristine = 磁盘树面，与环境
    无关）。工具链面由 `_current_report_recipe_hash` 承担。
    """
    from ..measurement.recipe import build_recipe, recipe_hash as _raw
    recipe, error = build_recipe(Path(project_root))
    if error is not None:
        return None
    basis = {k: v for k, v in recipe.items()
             if k not in ("recipe_hash", "toolchain")}
    return _raw(basis)

@lru_cache(maxsize=8)
def _current_report_recipe_hash_cached(project_root: str,
                                       _godot_sel: str) -> "str | None":
    from ..measurement.increment import _inject_toolchain
    from ..measurement.recipe import build_recipe

    recipe, error = build_recipe(Path(project_root))
    if error is not None:
        return None
    injected = _inject_toolchain(Path(project_root), dict(recipe))
    return injected.get("recipe_hash")

def _current_report_recipe_hash(project_root: str) -> "str | None":
    """当前树的注入域 report_recipe hash（工具链面；R1 两面判定的第二面）。

    C3-R23（R1/Leader 复核）：新鲜度 = 磁盘树面（`_fresh_recipe_hash`）
    与工具链面**同时**一致——只换 Godot/GUT/gqt 版本（或换
    `GQT_GODOT_BIN` 指向）而磁盘树不变时必须判不新鲜。本函数与
    orchestrator 建图同源同值（`_inject_toolchain` 重算 recipe_hash）。
    进程内缓存键含 `GQT_GODOT_BIN` 选择值：换 bin 指向即换键，同进程
    换环境不吃旧值；godot --version 子进程每 (root, bin) 一次，与
    `_probe_toolchain` 的「进程内探测一次」同一设计。"""
    return _current_report_recipe_hash_cached(
        str(Path(project_root).resolve()),
        os.environ.get("GQT_GODOT_BIN", ""))

current_report_recipe_hash = _current_report_recipe_hash



def map_preview_state(project_root: str, target_file: str) -> dict:
    """SEE-1606 §SPEC-P2：dry-run 预览的映射状态只读探测（零续新零 GUT）。

    §SPEC-035/S3：plan 的 map 状态来自契约 `status`（不再走旧旁路判定）——
    absent → 不做新鲜度计算（具名缺失直接给 map）；在场才经 status 全集
    判定（零副作用）；不可用/解析失败按保守未知披露。返回
    {"present", "fresh", "reason"}，reason ∈
    {map_missing, map_unusable, map_fresh, map_stale:<factor>}。"""
    path = map_path(project_root)
    if not path:
        return {"present": False, "fresh": None, "reason": "map_missing"}
    try:
        load_map(path)
    except Exception:  # noqa: BLE001 — 探测不得失败上抛（预览零副作用）
        return {"present": True, "fresh": None, "reason": "map_unusable"}
    from ..attrmap.map_contract import status
    try:
        from ..source_io import anchor_to_project_root
        # §SPEC-ANCHOR-PREVIEW：相对目标先按 project_root 锚定（与
        # runner 同源口径）——CWD≠root 时 fresh 判定不得因 CWD 相对解析
        # 误报 stale
        anchored = anchor_to_project_root(target_file, str(project_root))
        st = status(str(project_root), [anchored])
    except Exception:  # noqa: BLE001 — 同上，探测失败按未知保守披露
        return {"present": True, "fresh": None, "reason": "map_unusable"}
    if not st.get("present"):
        return {"present": False, "fresh": None, "reason": "map_missing"}
    if st.get("fresh"):
        return {"present": True, "fresh": True, "reason": "map_fresh"}
    # §SPEC-ANCHOR-PREVIEW LOW-L2：stale 前缀命名保持稳定
    detail = ",".join(st.get("factors") or []) or "stale"
    return {"present": True, "fresh": False, "reason": f"map_stale:{detail}"}

def load_map(path: str | Path) -> dict:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SelectionError(f"attribution map load failed: {e}") from e
    # SEE-1667 §SPEC-018(b)（D-004）：顶层不是对象（如 JSON 数组/标量）
    # 具名拒绝——修前对数组取 .get 抛裸 AttributeError 穿到调用方。
    if not isinstance(doc, dict):
        raise SelectionError(
            f"attribution map load failed: top-level JSON must be an "
            f"object, got {type(doc).__name__}")
    if doc.get("schema_version") != SCHEMA_VERSION:
        raise SelectionError(
            f"attribution map schema {doc.get('schema_version')!r} != "
            f"{SCHEMA_VERSION!r}")
    if not isinstance((doc.get("arms") or {}).get("gut_full"), dict):
        raise SelectionError("attribution map missing arms.gut_full")
    return doc


@lru_cache(maxsize=8)
def test_scripts_by_name(project_root: str) -> dict[str, tuple[str, ...]]:
    """测试脚本名 → res:// 路径元组（同名多路径保留全部，由调用方披露）。"""
    tests = Path(project_root) / "tests"
    out: dict[str, list[str]] = {}
    if tests.is_dir():
        for gd in sorted(tests.rglob("*.gd")):
            rel = gd.relative_to(Path(project_root)).as_posix()
            out.setdefault(gd.name, []).append("res://" + rel)
    return {k: tuple(v) for k, v in out.items()}

_test_scripts_by_name = test_scripts_by_name



def sha256_maybe(path: Path) -> str | None:
    try:
        return sha256_file(path)
    except OSError:
        return None

_sha256 = sha256_maybe



def arms_valid(states: dict) -> bool:
    """产物臂可用性：必须是**真执行过的测量**，空映射/零测试不是真值。

    SEE-1587 D3（QA 回归）：`state=="valid"` 不再直接放行——缺导入缓存等
    工具链失效会让 GUT 零测试退出 0，旧逻辑据此把 `state=valid/pairs=0`
    的产物当真值（后果：零引用短路输出假绿 `ok:true, mutants:0`）。
    判定（执行完整性证据优先）：
    - 无 bundle → False（没有测量产物）；
    - `probes_fired==0` 且非 vacuous → False（零测试/探针未点火 = 工具链
      ／接线失效，fail-loud；不得静默当作"空映射"）；
    - `pairs>0` → True（含 KOL 常态 run_error + 有边：既有失败面不影响
      归属观测）；
    - `pairs==0` 但探针确已点火/vacuous → True（**合法空面**：测试确已
      执行但无归属边/无可执行行）；
    - 旧产物（无 probes_fired 字段）→ 仅 `pairs>0` 可用，否则 False
      （无法证明测过 → fail-loud，重生成方向安全）。"""
    gut = (states or {}).get("gut_full") or {}
    bundles = int(gut.get("bundles") or 0)
    pairs = int(gut.get("pairs") or 0)
    if bundles <= 0:
        return False
    if pairs > 0:
        return True      # 有归属边 = 确已执行（含旧产物与 KOL run_error 常态）
    probes = int(gut.get("probes_fired") or 0)
    vacuous = bool(gut.get("vacuous"))
    # 无边场景：仅"探针确已点火"或 vacuous（零可执行行）可视为合法空面；
    # 零测试/无执行证据（含缺字段旧产物）→ False（fail-loud）
    return bool(vacuous or probes > 0)


def _gherkin_unavailable_payload(gh_state: dict) -> dict:
    """SEE-1631 §SPEC-015：invalid 臂的具名 unavailable 披露（行集与
    feature key 一律不出场）。"""
    return {"unavailable": True,
            "state": gh_state.get("state"),
            "invalid_reason": gh_state.get("invalid_reason"),
            "lines": [], "feature_keys": [],
            "consumption": ("not disclosed: invalid gherkin arm edges "
                            "are not truth (state=%s)"
                            % (gh_state.get("state"),))}

def _gherkin_arm_hits(arm: dict, rel: str) -> "tuple[set[int], set[str]]":
    """目标文件上的 gherkin 命中：(行集, 身份集)。line_to_tests 视图与
    script_to_lines 车道并集（与全量投影同口径）。"""
    lines: set[int] = set()
    idents: set[str] = set()
    for ln_s, ids in (arm.get("line_to_tests") or {}).get(rel, {}).items():
        lines.add(int(ln_s))
        idents.update(ids)
    for script, by_rel in (arm.get("script_to_lines") or {}).items():
        for ln in ((by_rel or {}).get(rel) or []):
            lines.add(int(ln))
            idents.add(str(script))
    return lines, idents

def gherkin_disclosure(doc: dict, rel: str) -> "dict | None":
    """SEE-1631 §SPEC-005：目标文件上的 gherkin 臂命中披露。

    语义（显式披露，不静默）：gherkin scenario 身份在 GUT-only 执行模型
    下不是可执行测试面——选面/投影保持 gut_full 单源口径不变；gherkin
    边只做披露（命中行、feature key、身份数）。"选中 gherkin 测试如何
    执行"属框架级决策，经 Owner 裁决前不静默丢弃、不静默扩大选面。
    SEE-1631 §SPEC-015：gherkin 臂 state!=valid 时其边不得当命中——
    披露转为具名 unavailable（state/invalid_reason 在场），行集与
    feature key 一律不出场；valid 时披露不变。
    无 gherkin 臂或目标文件无 gherkin 边 → None（报告形状零变化）。"""
    arm = (doc.get("arms") or {}).get("gherkin")
    if not isinstance(arm, dict):
        return None
    if not (arm.get("test_to_lines") or arm.get("script_to_lines")):
        return None
    gh_state = ((doc.get("arms_state") or {}).get("gherkin") or {})
    if gh_state.get("state") != "valid":
        return _gherkin_unavailable_payload(gh_state)
    lines, idents = _gherkin_arm_hits(arm, rel)
    if not lines:
        return None
    from ..measurement.attribution import gherkin_feature_of

    keys = sorted({k for k in (gherkin_feature_of(i) for i in idents)
                   if k})
    return {"lines": sorted(lines), "feature_keys": keys,
            "identities": len(idents),
            "consumption": ("disclosed_only: gherkin scenario identities "
                            "are not executable test faces in the GUT-only "
                            "mutation model; selection/coverage stay "
                            "gut_full-based")}

_gherkin_disclosure = gherkin_disclosure



class SelectionError(Exception):
    """映射装载/绑定违例。"""

class MutationSelectionError(SelectionError):
    """选面不可用 → fail-loud 拒跑（Owner 定稿：取消自动全脸；全脸仅显式审计）。"""

    def __init__(self, reason: str, detail: str | None = None):
        self.reason = reason
        self.detail = detail
        super().__init__(reason + (f": {detail}" if detail else ""))



def tests_for_target(root: str, arm: dict, rel: str) -> tuple[list[str], list[str]]:
    """map 视图查询：目标文件 → 测试脚本集（test 车道 ∪ script 车道）。
    （SEE-1771 r5 自 mutation/truth_lines 迁入——地图视图查询归地图域。）"""
    names: set[str] = set()
    for identity, files in (arm.get("test_to_files") or {}).items():
        if rel in files:
            # C3-R21（D2）：身份脚本段两形态（真建图 res:// 全路径 /
            # 合成夹具裸 basename）按 basename 反查 `test_scripts_by_name`。
            names.add(Path(identity.split("::", 1)[0]).name)
    for identity, files in (arm.get("script_to_files") or {}).items():
        if rel in files:
            names.add(Path(identity).name)
    by_name = test_scripts_by_name(root)
    scripts: list[str] = []
    ambiguous: list[str] = []
    for name in sorted(names):
        paths = by_name.get(name)
        if not paths:
            continue
        if len(paths) > 1:
            ambiguous.append(name)
        scripts.extend(paths)
    return sorted(set(scripts)), ambiguous

