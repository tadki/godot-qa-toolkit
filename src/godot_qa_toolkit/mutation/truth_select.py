
"""SEE-1581 — mutation 选面改「运行时真值映射」（A09 后静态归属零消费者）。

合同（Owner 2026-11-14 拍板 + ④ 实测数据）：

- **映射来源**：measurement 归属产物（行级主真值），位置由代码决定
  （定案 20：项目唯一一份 map 在默认位置）；
- **新鲜判据**：产物 `report_recipe_hash` 与本树现值一致（含 toolchain 注入
  口径；按 project_root 记忆化）+ **目标文件 sha256 与产物 `file_sha256`
  绑定一致**；任一不满足 → 视为过期，自动增量/重建一次后重判，仍不可用
  → fail-loud（`MutationSelectionError`，Owner 定稿：取消自动全脸）；
- **选面**：file → 测试脚本集（test 车道 ∪ script 车道）→ 选择目录
  （`.qa-cache/gqt-attr-select/<sel-id>/`）内的 `extends` 包装脚本
  （文件名与原名一致，GUT 经继承收集；KOL 实测精确命中 Scripts/Tests 计数）——
  `tests_glob` 仍是单一 res:// 目录，下游 resume/coverage/worker 零分叉；
- **零引用短路**：新鲜映射且集合为空 → 短路（`zero_ref=True`，来源
  `runtime_mapping`）；无映射/过期 → 严格模式 fail-loud 拒跑；
- **kill 证书归属**：`RuntimeOwnership` 以映射身份（`script.gd::test`）解析
  killer 脚本；无新鲜映射 → 不产出证书（fail-safe 只偏向重跑），不混用静态
  索引。
"""

from __future__ import annotations
from ..digest import sha256_file
from .map_plan import MapLockWaitTimeoutError

import hashlib
import json
import os
import shutil
import sys
import time
from functools import lru_cache
from pathlib import Path

# SEE-1587：行级主真值 schema。旧产物在 load_map / validate_refresh
# 处 fail-loud（schema 不符即拒），无兼容别名。SEE-1631：/7——gherkin
# 臂归属接入（gherkin:// 身份形态 + feature/scenario 反查视图）。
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


from .truth_lines import (  # noqa: F401 — 迁移绑定保持引用面
    SELECT_ROOT,
    RuntimeOwnership,
    _line_script_sets,
    _resolve_script_paths,
    _tests_for_target,
    materialize_selection,
    ownership_for,
    parse_lines_spec,
)
class SelectionError(Exception):
    """映射装载/绑定违例。"""


class MutationSelectionError(SelectionError):
    """选面不可用 → fail-loud 拒跑（Owner 定稿：取消自动全脸；全脸仅显式审计）。"""

    def __init__(self, reason: str, detail: str | None = None):
        self.reason = reason
        self.detail = detail
        super().__init__(reason + (f": {detail}" if detail else ""))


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


def _roots_of(files: list[str], project_root: str) -> list[str]:
    """变更文件 → 目标面 roots（相对 project_root 的首层目录并集）。

    §SPEC-PLANFIRST 根修：相对路径**先按 project_root 锚定**（与 runner
    `anchor_to_project_root` 同源口径）再求首层目录——此前按进程 CWD
    resolve，CWD≠项目根时 relative_to 抛 ValueError → 目标被跳过 →
    静默回退全工程（KOL 实测放大到 824 文件含 tests/，源码契约断言
    必坏）。fallback 到工程根仍会发生（首层文件/工程外路径），但必须
    具名披露，不再静默。"""
    import sys as _sys
    from ..source_io import anchor_to_project_root

    root = Path(project_root).resolve()
    tops: set[str] = set()
    skipped = 0
    for f in files:
        anchored = Path(anchor_to_project_root(f, project_root)).resolve()
        try:
            rel = anchored.relative_to(root)
        except ValueError:
            # 工程外路径（如其它检出/临时目录）：无法映射首层目录
            skipped += 1
            continue
        if len(rel.parts) > 1:
            tops.add(str(root / rel.parts[0]))
    if not tops:
        # fallback 到工程根（首层文件/工程外路径）→ 面=全工程，必须具名
        # 披露（§SPEC-PLANFIRST：禁止静默放大）
        reason = (f"{skipped} file(s) outside project root" if skipped
                  else "top-level file(s) (no parent directory to scope)")
        print(f"measure: targets_root_fallback ({reason}) — target face "
              f"widened to the whole project root ({root}); pass paths in "
              f"project subdirectories to narrow it", file=_sys.stderr)
    return sorted(tops) or [str(root)]


def _targets_under(roots: list[str]) -> list[str]:
    return sorted({str(p) for r in roots
                   for p in Path(r).rglob("*.gd") if p.is_file()})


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


def _intolerant_tests_config() -> "dict | list | None":
    """§SPEC-PLANFIRST 任务 1：源码契约用例的 --intolerant-tests 声明
    豁免接线（env 单点；中断报告草稿可直接保存后经此生效）。"""
    it_path = os.environ.get("GQT_MEASUREMENT_INTOLERANT_TESTS", "")
    if it_path.strip():
        return json.loads(Path(it_path.strip()).read_text(
            encoding="utf-8"))
    return None


def _fail_on_red_bits(doc: dict) -> list:
    """§SPEC-019 fail-on-red 的红证据清单：非 valid/disabled 臂（带
    invalid_reason）、partial 臂（排除数）、基线 partial。"""
    red_bits = []
    for arm_name, st in (doc.get("arms_state") or {}).items():
        if st.get("state") not in ("valid", "disabled"):
            red_bits.append(f"{arm_name}:"
                            f"{st.get('invalid_reason')}")
        elif st.get("excluded_tests"):
            red_bits.append(f"{arm_name}:partial("
                            f"{len(st['excluded_tests'])} excluded)")
    bfm = doc.get("baseline_failures_meta") or {}
    if bfm.get("status") == "partial":
        red_bits.append(f"baseline_partial:"
                        f"{len(bfm.get('excluded_tests') or [])}")
    return red_bits


def _ensure_targets_exact(files: "list[str]") -> "list[str]":
    """§SPEC-031/032（C3-R1 F1）：建图面 = 范围规则 production 宇宙——
    直接使用绝对路径目标清单，不经 _roots_of 首层目录推导，也不落
    targets_root_fallback 的"放大到工程根"回退（黑名单失效/根级白名单
    漏建/单文件白名单放大三类偏差的根因）。"""
    return sorted({str(Path(f).resolve()) if not str(f).startswith("/")
                   else str(Path(f)) for f in files})


def _ensure_generate(root: str, out: str, files: list[str],
                     timeout_s: int | None, action: str,
                     rebuild_reason: str | None, t0: float,
                     renew_deadline: "float | None" = None,
                     renew_budget_s: "int | float | None" = None,
                     renew_budget_source: str = "",
                     shard_width: int = 6, gherkin_shards: int = 4) -> str:
    """`measure run --test-attribution` 一次（原子写）；台账披露。
    SEE-1668 §SPEC-003：renew_deadline 三元组透传到插桩制备段的逐文件
    边界（Owner 2-b）；未传时行为与改前一致。"""
    from ..measurement.orchestrator import run_measurement
    from ..measurement.recipe import build_recipe
    from ..projectroot import ensure_import_cache
    # SEE-1605：缺 `.godot` 缓存的插桩 GUT 零命中致生成落空——首个插桩 GUT
    # 前强制导入引导；warmed 时缓存校验廉价通过，失败由 ensure_map 具名外抛。
    ensure_import_cache(root)
    recipe, error = build_recipe(Path(root))
    if error is not None:
        raise SelectionError(f"recipe unavailable: {error}")
    targets = _ensure_targets_exact(files)
    missing = [t for t in targets if not Path(t).is_file()]
    if missing:
        raise SelectionError(
            f"attribution_generate_failed: target files do not exist: "
            f"{sorted(missing)[:6]}")
    tmp = _unique_tmp(out)
    try:
        it_cfg = _intolerant_tests_config()
        # SEE-1631 §SPEC-019：auto map 构建与 measure run --test-attribution
        # 同形态——不再前置未插桩全脸基线 GUT（全绿零额外运行）；红了按
        # gut_full 既有懒基线语义在臂门控内分类（既有失败具名吸收标
        # partial / 疑似插桩不耐受车道），gherkin 臂按 §SPEC-017 只对照
        # 红 feature。臂超时沿用参数/env 来源（不做事前校准）。
        print("mutation: auto map build without uninstrumented baseline "
              "preflight (SEE-1631 §SPEC-019) — arm timeout from "
              "parameter/env; red handling runs post-build via arm gates",
              file=sys.stderr)
        measurement = run_measurement(
            root, targets, recipe, test_attribution=True,
            attribution_out=tmp,
            intolerant_config=it_cfg,
            renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards,
            **({"timeout_s": int(timeout_s)}
               if timeout_s is not None else {}))
        # §SPEC-010（工作项 G-R9）：变异内部触发的建图腿诊断吸收进当次
        # mutation 累积面（随 mutation 输出披露；判定不消费）。
        from .runner import note_shadowio_leg_diagnostics
        note_shadowio_leg_diagnostics()
        doc = load_map(tmp)
        # §SPEC-019：显式 fail-on-red = 拒绝安装该 map 的 fail-loud
        # （默认路径：红在臂门控内被既有失败吸收/车道化并标 partial，
        # map 照常安装、partial 披露在场）。tmp 产物经 finally 清理。
        from ..measurement.orchestrator import fail_on_red_baseline
        if fail_on_red_baseline():
            red_bits = _fail_on_red_bits(doc)
            if red_bits:
                raise MutationSelectionError(
                    "fail_on_red_baseline: refusing to install auto-built "
                    f"attribution map — red evidence: {sorted(red_bits)}")
        gate = _build_gate_fail_reason(doc, annex=False)
        if gate is not None:
            # §SPEC-PREFLIGHT×PLANFIRST steer：新增失败的中断报告从
            # measurement 返回的原始臂结果提取（映射 doc 的 arms 投影
            # 不含 test_failures）——annex 单点附加分类/选项。SEE-1717
            # M-1/R-2：草稿落证据文件（可保存），消息不再内联 JSON。
            gate = _intolerance_annex(
                gate, measurement if isinstance(measurement, dict) else {})
            dp = (_persist_intolerance_draft(root, measurement)
                  if isinstance(measurement, dict) else None)
            if dp:
                gate += f" | declaration draft: {dp}"
            raise MutationSelectionError(
                "generated mapping has invalid arms "
                f"({gate})")
        os.replace(tmp, out)
    finally:
        Path(tmp).unlink(missing_ok=True)
    event = {"action": action, "map": out,
             "targets": len(targets),
             "wall_s": round(time.monotonic() - t0, 3), "ok": True}
    if rebuild_reason:
        event["reason"] = rebuild_reason
    _record(event)
    return out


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


def ensure_map(project_root: str | Path, files: list[str],
               timeout_s: int | None = None, *,
               force: bool = False,
               renew_deadline: "float | None" = None,
               renew_budget_s: "int | float | None" = None,
               renew_budget_source: str = "",
               shard_width: int = 6, gherkin_shards: int = 4) -> str | None:
    """map 建图/重建阶梯的内部入口（§SPEC-029：每个项目唯一一份 map，
    不设显式只读例外——过期同样原地重建，原子写 + `<map>.lock` 串行化）。
    新鲜度判定与"要不要刷"的决策已单点收口 map 契约 `status`/`refresh`
    （§SPEC-035/S2，续新只在 prepare）；不可用（旧 schema/解析失败）→
    原子重建；失败台账记录后 fail-loud（全脸仅显式 `--select full` 审计
    开关）。

    force=True = 续新全量重建——**不删旧 map**，直接原子替换目标路径
    （失败路径旧 map 字节不变）。
    SEE-1668 §SPEC-003（Owner 2-b）：renew_deadline 三元组透传到插桩
    制备段的逐文件预算边界；未传（mutation 等其它调用方）时行为与改前
    一致。"""
    root = str(Path(project_root).resolve())
    if mode() == "off":
        return map_path(root)
    return _ensure_map_locked(root, files, timeout_s, force,
                              renew_deadline=renew_deadline,
                              renew_budget_s=renew_budget_s,
                              renew_budget_source=renew_budget_source,
                              shard_width=shard_width,
                              gherkin_shards=gherkin_shards)


def _ensure_map_locked(root, files, timeout_s, force,
                       renew_deadline=None, renew_budget_s=None,
                       renew_budget_source="", shard_width=6,
                       gherkin_shards=4):
    """ensure_map 主体（定案 20：项目唯一一份 map 在默认位置）。"""
    from .map_contract import MapContractError

    existing, rebuild_reason = (None, "forced_rebuild") if force else \
        _default_map_reuse(map_path(root))
    if existing and not force:
        # §SPEC-035/S2：新鲜度统一经 map 契约 status。
        from .map_contract import status as _map_contract_status

        if not _map_contract_status(root, files).get("fresh"):
            existing = None
        else:
            return existing
    # §SPEC-012 HIGH-2：默认位置旧 schema/无效状态 → 原子重建。
    out = default_map_path(root)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    _ensure_map_dir_self_ignored(out)
    t0 = time.monotonic()
    _lock_wait, _lock_src = resolve_map_lock_wait_s(
        timeout_s if timeout_s else 600)
    with _refresh_lock(out, wait_timeout_s=_lock_wait,
                       wait_source=_lock_src):
        existing, reason = (None, "forced_rebuild") if force else \
            _default_map_reuse(map_path(root))
        if existing and not force:
            return existing                # 双检：等锁期间可能已被生成/重建
        rebuild_reason = rebuild_reason or reason
        action = "rebuild" if rebuild_reason else "generate"
        try:
            out = _ensure_generate(root, out, files, timeout_s, action,
                                   rebuild_reason, t0,
                                   renew_deadline=renew_deadline,
                                   renew_budget_s=renew_budget_s,
                                   renew_budget_source=renew_budget_source,
                                   shard_width=shard_width,
                                   gherkin_shards=gherkin_shards)
            return out
        except MutationSelectionError as e:
            _record({"action": action, "ok": False, "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise
        except MapContractError as e:
            # SEE-1668 §SPEC-003（Owner 2-b）：插桩制备段预算耗尽的具名
            # 失败直通——CLI 层出同型具名超时信封；生成台账保留，旧图
            # 字节不变（未装填构造性成立）。
            _record({"action": action, "ok": False, "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise
        except Exception as e:  # noqa: BLE001 — 生成失败 fail-loud
            _record({"action": action, "ok": False, "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise MutationSelectionError("attribution_generate_failed",
                                         str(e)) from e

def _increment_apply(root: str, path: str, changed: list[str],
                     timeout_s: int | None, t0: float) -> None:
    """锁内增量执行：唯一 tmp 落盘 + 守恒校验 + os.replace。"""
    from ..measurement.increment import run_attribution_increment
    from ..measurement.recipe import build_recipe

    recipe, error = build_recipe(Path(root))
    if error is not None:
        raise SelectionError(f"recipe unavailable: {error}")
    current = load_map(path)
    targets = [str(Path(root) / f)
               for f in (current.get("target_files") or [])]
    if not targets:
        raise SelectionError("baseline missing target_files")
    tmp = _unique_tmp(path)
    try:
        report = run_attribution_increment(
            root, targets, recipe, path, changed, tmp,
            timeout_s=int(timeout_s) if timeout_s is not None else 180)
        try:
            validate_refresh(load_map(path), load_map(tmp))
        except MutationSelectionError as e:
            if "suspected_instrumentation_intolerance" in str(e):
                dp = _persist_intolerance_draft(root, load_map(tmp))
                if dp:
                    raise MutationSelectionError(
                        f"{e} | declaration draft: {dp}") from e
            raise
        os.replace(tmp, path)
        _ensure_map_dir_self_ignored(path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    event = {"action": "increment", "changed": changed, "map": path,
             "mode": report.get("mode"),
             "rerun_scripts": report.get("rerun_scripts") or [],
             "wall_s": round(time.monotonic() - t0, 3), "ok": True}
    # SEE-1666 §SPEC-006：mode 只装形态值后，原因码经 reason 披露（GUT
    # 侧全量回退为 full + 回退原因码）；普通增量无原因码，键不得在场
    # （Atlas 复核 R1：默认路径事件与基点逐键一致，无 reason: null）。
    if report.get("reason") is not None:
        event["reason"] = report["reason"]
    _record(event)


def _auto_increment(project_root: str, path: str, doc: dict,
                    rel: str,
                    changed_extra: list[str] | None = None,
                    timeout_s: int | None = None
                    ) -> tuple[bool, str | None]:
    """过期映射默认增量更新（串行化 + 守恒校验 + fail-loud）。

    锁内**重读基线**再合并（并发写者读到旧基线是 HIGH-2 丢边的根因），
    唯一 tmp 落盘后校验「非重跑身份零丢失」，失真直接抛
    MutationSelectionError（不静默交付，fail-loud 拒跑）。"""
    root = str(Path(project_root).resolve())
    t0 = time.monotonic()
    _lock_wait, _lock_src = resolve_map_lock_wait_s(
        timeout_s if timeout_s else 600)
    with _refresh_lock(path, wait_timeout_s=_lock_wait,
                       wait_source=_lock_src):
        current = load_map(path)            # 锁内重读（并发写者可能已更新）
        # §SPEC-032/D1 锁内新鲜度复检：并发对端已把 map 刷到新鲜 → 直接
        # 合并返回（后到者不重复增量腿——多余增量腿消除）
        from .verdict_source import assert_map_fresh
        try:
            assert_map_fresh(root, current, [rel])
            return True, None
        except Exception:  # noqa: BLE001 — 仍 stale → 继续本方增量
            pass
        changed = sorted({rel, *(changed_extra or [])})
        drift = _tests_face_drift(root, current)
        changed = sorted(set(changed) | set(drift["changed"])
                         | set(drift["removed"]))
        key = (root, tuple(changed))
        if key in _INCREMENTED:
            return True, None
        try:
            _increment_apply(root, path, changed, timeout_s, t0)
            _INCREMENTED.add(key)
            return True, None
        except MutationSelectionError as e:
            _record({"action": "increment", "changed": changed, "ok": False,
                     "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise
        except Exception as e:  # noqa: BLE001 — 增量失败不静默交付
            _record({"action": "increment", "changed": changed, "ok": False,
                     "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise MutationSelectionError("attribution_increment_failed",
                                         str(e)) from e

@lru_cache(maxsize=8)
def _current_tests_face(project_root: str) -> dict[str, str]:
    """tests-face 指纹（A11 单一实现）：本体在 coverlink.current_tests_face，
    此处仅保留选面路径的进程内缓存语义。"""
    from .coverlink import current_tests_face
    return current_tests_face(project_root)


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
    from .map_contract import status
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
def _test_scripts_by_name(project_root: str) -> dict[str, tuple[str, ...]]:
    """测试脚本名 → res:// 路径元组（同名多路径保留全部，由调用方披露）。"""
    tests = Path(project_root) / "tests"
    out: dict[str, list[str]] = {}
    if tests.is_dir():
        for gd in sorted(tests.rglob("*.gd")):
            rel = gd.relative_to(Path(project_root)).as_posix()
            out.setdefault(gd.name, []).append("res://" + rel)
    return {k: tuple(v) for k, v in out.items()}


def _file_rel(project_root: str, target_file: str) -> str:
    p = Path(target_file).resolve()
    return p.relative_to(Path(project_root).resolve()).as_posix()


def _sha256(path: Path) -> str | None:
    try:
        return sha256_file(path)
    except OSError:
        return None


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


def _gherkin_disclosure(doc: dict, rel: str) -> "dict | None":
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
    from ..measurement.attribution import _gherkin_feature_of

    keys = sorted({k for k in (_gherkin_feature_of(i) for i in idents)
                   if k})
    return {"lines": sorted(lines), "feature_keys": keys,
            "identities": len(idents),
            "consumption": ("disclosed_only: gherkin scenario identities "
                            "are not executable test faces in the GUT-only "
                            "mutation model; selection/coverage stay "
                            "gut_full-based")}


def _evaluate(root: str, rel: str, doc: dict) -> dict:
    """单次新鲜性判定 → {ok, reason, scripts, ambiguous, mapping}。

    §SPEC-029（Leader 复核修正）：谓词单一实现——共享
    `verdict_source.assert_map_fresh`（recipe pristine/project_face/
    工具链 + file_sha256 全集 + tests_face + 宇宙新增生产检出），本处
    只保留"该文件在宇宙内且已绑定"的结构门与选面产出。"""
    mapping = {"path": None, "file_sha256_bound": False,
               "recipe_hash_ok": False, "arms_valid": arms_valid(
                   doc.get("arms_state") or {})}
    want_hash = (doc.get("file_sha256") or {}).get(rel)
    have_hash = _sha256(Path(root) / rel)
    mapping["file_sha256_bound"] = bool(want_hash) and want_hash == have_hash
    if not mapping["arms_valid"]:
        return {"ok": False, "reason": "measurement_invalid",
                "scripts": [], "ambiguous": [], "mapping": mapping}
    if not mapping["file_sha256_bound"]:
        return {"ok": False, "reason": "file_binding_missing_or_stale",
                "scripts": [], "ambiguous": [], "mapping": mapping}
    from .verdict_source import BaselineSourceError, assert_map_fresh

    try:
        assert_map_fresh(root, doc, [rel])
    except BaselineSourceError as e:
        mapping["freshness_reason"] = str(e)
        # 既有 granular reason 契约名保持稳定（调度/契约测试单源）——
        # 共享谓词消息 → 首因 reason 映射
        msg = str(e)
        if "tests_face drift" in msg:
            reason = "tests_face_drift"
        elif "recipe_hash_pristine stale" in msg:
            reason = "recipe_hash_stale"
        elif "unbuildable" in msg:
            # C3-R28（D4）：配置面建图时可构建、现在不可构建的 granular
            # reason（选面出口与 status 因素同一标签族——不新鲜原因全部具名）
            reason = "recipe_unbuildable"
        elif "report_recipe_hash drift" in msg:
            # C3-R23（R1）：工具链面漂移的 granular reason（选面出口
            # 与 status 因素同一标签族——不新鲜原因全部具名）
            reason = "report_recipe_hash_drift"
        elif "new universe file" in msg:
            reason = "production_new_file"
        else:
            reason = "file_binding_missing_or_stale"
        return {"ok": False, "reason": reason, "detail": msg,
                "scripts": [], "ambiguous": [], "mapping": mapping}
    scripts, ambiguous = _tests_for_target(root, doc["arms"]["gut_full"], rel)
    return {"ok": True, "reason": "fresh_runtime_mapping",
            "scripts": scripts, "ambiguous": ambiguous, "mapping": mapping,
            "gherkin": _gherkin_disclosure(doc, rel)}


def _regenerate(project_root: str, path: str, rel: str,
                timeout_s: int | None = None) -> bool:
    """旧 schema/无 file_sha256 的产物 → 整份重建到同一路径（auto 模式）。"""
    key = f"{Path(project_root).resolve()}::{path}"
    if key in _REGENERATED:
        return True
    t0 = time.monotonic()
    try:
        from ..measurement.orchestrator import run_measurement
        from ..measurement.recipe import build_recipe
        root = str(Path(project_root).resolve())
        recipe, error = build_recipe(Path(root))
        if error is not None:
            raise SelectionError(f"recipe unavailable: {error}")
        doc = load_map(path)
        targets = [str(Path(root) / f)
                   for f in (doc.get("target_files") or [])]
        if not targets:
            raise SelectionError("baseline missing target_files")
        tmp = _unique_tmp(path)
        try:
            run_measurement(root, targets, recipe, test_attribution=True,
                          attribution_out=tmp,
                          **({"timeout_s": int(timeout_s)}
                             if timeout_s is not None else {}))
            from .runner import note_shadowio_leg_diagnostics
            note_shadowio_leg_diagnostics()  # §SPEC-010（G-R9）同上
            try:
                validate_refresh(load_map(path), load_map(tmp))
            except MutationSelectionError as e:
                if "suspected_instrumentation_intolerance" in str(e):
                    dp = _persist_intolerance_draft(root, load_map(tmp))
                    if dp:
                        raise MutationSelectionError(
                            f"{e} | declaration draft: {dp}") from e
                raise
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
        _REGENERATED.add(key)
        _record({"action": "regenerate", "map": path, "trigger": rel,
                 "wall_s": round(time.monotonic() - t0, 3), "ok": True})
        return True
    except Exception as e:  # noqa: BLE001
        _record({"action": "regenerate", "map": path, "trigger": rel,
                 "ok": False, "error": str(e),
                 "wall_s": round(time.monotonic() - t0, 3)})
        return False


def _finish(base: dict, strict: bool) -> dict:
    """收口：strict 模式下非 runtime_mapping 结果一律 fail-loud。"""
    if strict and base.get("source") != "runtime_mapping":
        raise MutationSelectionError(
            base.get("reason") or "attribution_selection_unavailable",
            _detail_of(base))
    return base


def _detail_of(base: dict) -> str | None:
    mp = base.get("mapping") or {}
    bits = []
    if mp:
        bits.append(f"file_sha256_bound={mp.get('file_sha256_bound')}")
        # §SPEC-029 谓词单一实现：新鲜原因随共享谓词消息具名
        bits.append(f"arms_valid={mp.get('arms_valid')}")
        if mp.get("freshness_reason"):
            bits.append(f"freshness={mp['freshness_reason'][:160]}")
    if base.get("ambiguous_names"):
        bits.append(f"ambiguous={base['ambiguous_names'][:3]}")
    if base.get("universe_guidance"):
        # SEE-1623 M10：universe 缺目标的可操作重建指引随 detail 出信封。
        bits.append(base["universe_guidance"])
    return ", ".join(bits) or None


def _resolve_renew(root, path, doc, rel, timeout_s) -> bool:
    """mode=auto 的映射续新：无 file_sha 基线 → 全量重建；有 → 增量更新
    （tests_face 漂移并集为 changed）。返回是否成功。"""
    if not (doc.get("file_sha256") or {}):
        return _regenerate(root, path, rel, timeout_s=timeout_s)
    drift = _tests_face_drift(root, doc)
    extra = drift["changed"] + drift["removed"]
    renewed, _err = _auto_increment(root, path, doc, rel,
                                    changed_extra=extra,
                                    timeout_s=timeout_s)
    return renewed


def _resolve_materialize(root, base, scripts, strict) -> dict:
    """新鲜映射脚本集 → 选择目录物化（OSError → 具名 reason / strict 抛）。"""
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        base["reason"] = f"selection_materialize_failed:{e}"
        return _finish(base, strict)
    base.update({"source": "runtime_mapping", "tests": scripts,
                 "tests_glob": sel_dir, "reason": "fresh_runtime_mapping"})
    return base


def _resolve_entry_doc(root, path, target_file, base, strict) -> tuple:
    """映射装载与 rel 解析守卫；失败直接返回 (None, finished_base)。"""
    try:
        doc = load_map(path)
    except SelectionError as e:
        base["reason"] = f"map_invalid:{e}"
        return None, _finish(base, strict)
    try:
        rel = _file_rel(root, target_file)
    except ValueError:
        base["reason"] = "target_outside_project"
        return None, _finish(base, strict)
    return (doc, rel), None


def _auto_renew_step(root, path, doc, rel, evaluation, *, auto,
                     renew, timeout_s, base, strict) -> "tuple[dict, dict | None]":
    """过期映射的 auto 续新一步（D2 语义；定案 20 后无显式只读形态）。
    renew=False（dry-run）抑制全部续新——零 GUT；续新成功返回刷新后的
    evaluation，续新后装载失败返回终态 base。"""
    if evaluation["ok"] or not (auto and renew):
        return evaluation, None
    if not _resolve_renew(root, path, doc, rel, timeout_s):
        return evaluation, None
    try:
        renewed = _evaluate(root, rel, load_map(path))
        renewed["mapping"]["path"] = path
        return renewed, None
    except SelectionError as e:
        base["reason"] = f"auto_update_reload_failed:{e}"
        return evaluation, _finish(base, strict)


def _stale_decision_reason(evaluation_reason: str, *, auto: bool) -> str:
    """过期终态 reason 合成：续新已试仍 stale 统一标注 still_stale。"""
    return ("auto_update_still_stale:" if auto else "") + evaluation_reason


def _universe_target_gate(base: dict, evaluation: dict, doc: dict, rel: str,
                          *, auto: bool, project_root: str = "") -> bool:
    """SEE-1623 M10：预存映射 universe 不含目标 → 增量通道无法归类该路径
    （unknown_changed_paths 必失败且白跑一次 gut_full 臂）——零 GUT 具名
    失败，指向包含该目标的重建路径（F5/组8 缺陷收口）。这道门与续新无关：
    run 侧固定不续新（§SPEC-035/S4）后同样生效，否则宇宙外目标会退化为
    误导性的 auto_update_still_stale。

    SEE-1667 R-BUG-7：目标按项目自己的 scope 分类落在生产宇宙之外时
    （测试类/非生产），refresh the map 按构造不可能成功——指引改指
    production universe，不再建议重建。

    命中时写入 base（reason= target_not_in_map_universe + universe_guidance）
    并返回 True（调用方 `_finish(base, strict)` 终止）。"""
    if (auto
            and evaluation.get("reason") == "file_binding_missing_or_stale"
            and (doc.get("file_sha256") or {})
            and rel not in (doc.get("file_sha256") or {})):
        base["reason"] = "target_not_in_map_universe"
        if project_root and _outside_production_universe(project_root, rel):
            base["universe_guidance"] = (
                f"{rel} is outside the project's production scope universe "
                "(tests/non-production per .gqt-scope.json rules / gutconfig "
                "test face) — the attribution map cannot bind it and "
                "refreshing the map will not help; pass an explicit "
                "production .gd target (see `gqt measure scope`)")
        else:
            base["universe_guidance"] = (
                f"the existing attribution map does not bind {rel} — refresh "
                "the map so the target enters its universe (`gqt measure "
                "map-update` rebuilds it in place; the map is unique and its "
                "location is decided by code, §SPEC-036)")
        return True
    return False


def _outside_production_universe(project_root: str, rel: str) -> bool:
    """目标是否在生产宇宙之外（classify.gd_universe；范围规则不可读时
    保守按「宇宙内」处理——保留 refresh 指引，不扩大门的语义）。"""
    from ..measurement.classify import ScopeError, gd_universe
    try:
        universe = set(gd_universe(project_root))
    except ScopeError:
        return False
    return ("res://" + rel) not in universe


outside_production_universe = _outside_production_universe


def resolve_selection(project_root: str | Path, target_file: str,
                      strict: bool = True,
                      timeout_s: int | None = None,
                      renew: bool = True) -> dict:
    """目标 → 文件级选面决策（严格模式不可用即 fail-loud）。mode=auto：
    映射过期自动增量/重建一次后重判（台账披露）；strict=False 供证书
    归属等只读旁路（返回 full_face 描述，不抛）。renew=False（dry-run）
    抑制全部续新（零 GUT）。语义分驻 `_auto_renew_step` /
    `_stale_decision_reason`（定案 20/21：显式 map 形态已退役）。"""
    root = str(Path(project_root).resolve())
    base = {"source": "full_face", "reason": None, "tests": [],
            "tests_glob": None, "zero_ref": False, "mapping": None,
            "ambiguous_names": []}
    path = map_path(root)
    if path is None:
        base["reason"] = "no_attribution_map"
        return _finish(base, strict)
    loaded, done = _resolve_entry_doc(root, path, target_file, base, strict)
    if done is not None:
        return done
    doc, rel = loaded
    auto = mode() == "auto"
    evaluation = _evaluate(root, rel, doc)
    base["gherkin"] = evaluation.get("gherkin")
    evaluation["mapping"]["path"] = path
    if _universe_target_gate(base, evaluation, doc, rel, auto=auto,
                             project_root=root):
        return _finish(base, strict)
    evaluation, terminal = _auto_renew_step(
        root, path, doc, rel, evaluation, auto=auto,
        renew=renew, timeout_s=timeout_s, base=base, strict=strict)
    if terminal is not None:
        return terminal
    base["mapping"] = evaluation["mapping"]
    if not evaluation["ok"]:
        base["reason"] = _stale_decision_reason(
            evaluation["reason"], auto=auto)
        return _finish(base, strict)
    if evaluation["ambiguous"]:
        # 同名跨脚本 → 身份不可判定：不猜（严格模式 fail-loud）
        base["ambiguous_names"] = evaluation["ambiguous"]
        base["reason"] = "ambiguous_test_names"
        return _finish(base, strict)
    scripts = evaluation["scripts"]
    if not scripts:
        base.update({"source": "runtime_mapping", "zero_ref": True,
                     "reason": "mapping_says_no_tests"})
        return base
    return _resolve_materialize(root, base, scripts, strict)


def function_tests(project_root: str, doc: dict, rel: str,
                   fid: str) -> tuple[list[str], list[str]]:
    """映射内 function→tests（test 车道；多轮并集口径即产物边集本身）。

    返回 (测试脚本 res:// 列表, 同名歧义名列表)。"""
    names: set[str] = set()
    for identity, fids in ((doc.get("arms") or {}).get("gut_full", {})
                           .get("test_to_functions") or {}).items():
        if fid in fids:
            # C3-R21（D2）：真建图身份脚本段是 res:// 全路径——按 basename
            # 反查 `_test_scripts_by_name`，两形态归一。
            names.add(Path(identity.split("::", 1)[0]).name)
    by_name = _test_scripts_by_name(str(Path(project_root).resolve()))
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


# ---------------------------------------------------------------- 行级选面
# SEE-1587 §SPEC-004：默认 mutation 选面语义——行事实反查 line→tests，
# 同签名行集合共享一个选择目录 glob；无映射测试的行默认标 uncovered、
# 卡尺显式披露 no_mapped_tests 后执行（公平重跑通道，不静默丢弃）。


def _line_group_load(root, target_file, file_sel) -> tuple:
    """runtime_mapping 守卫（S2.2 必携带 resolved map path——缺失具名
    fail-loud，绝不回退默认路径重猜）+ 映射装载与 rel 解析。"""
    path = (file_sel.get("mapping") or {}).get("path")
    if not path:
        raise MutationSelectionError(
            "selection_metadata_inconsistent",
            "line_group: source=runtime_mapping without a resolved map "
            "path — refusing to re-guess the default attribution map")
    try:
        doc = load_map(path)
        rel = _file_rel(root, target_file)
    except (SelectionError, ValueError) as e:
        raise MutationSelectionError("line_selection_load_failed",
                                     str(e)) from e
    return doc, rel


def _line_folded_facts(root, rel, want, doc) -> tuple:
    """SEE-1691 §SPEC-001：续行位点按折叠后的语句起始行取行事实（行事实
    键 = 语句起始行）；结果按原始请求行键控——no_mapped 披露语义不变，
    折叠映射（仅非恒等项）随 selection 具名披露。"""
    from .sitefold import fold_for_file
    folded, _unattributed = fold_for_file(root, rel, want)
    lookup = {folded.get(ln, ln) for ln in want}
    per_line_folded = _line_script_sets(doc, rel, lookup)
    per_line = {ln: per_line_folded.get(folded.get(ln, ln), set())
                for ln in want}
    return folded, lookup, per_line


def _line_tests_allow(doc, rel, lookup) -> dict:
    """SEE-1610 §SPEC-IMPL：组内 test 级 allowlist（--lines 串行路径与
    planning 并行 chunk 同源；runner 入口按开关解析后下发宿主）。"""
    from .truth_lines import line_identity_sets
    idents, lane = line_identity_sets(doc, rel, lookup)
    ident_set: set[str] = set()
    for ls in idents.values():
        ident_set.update(ls)
    return {"identities": sorted(ident_set), "script_lane": sorted(lane)}


def resolve_line_group_selection(project_root: str | Path, target_file: str,
                                 lines: "list[int] | set[int]",
                                 file_selection: dict | None = None,
                                 strict: bool = True) -> dict:
    """行集合 → 测试脚本并集 → 单一选择目录 glob（行级选面唯一入口）。

    返回 dict：source ∈ {line_mapping, no_mapped_tests, file-level 透传}；
    `no_mapped_tests` = 请求行中无任何映射测试的行（默认路径消费侧标
    uncovered；卡尺消费侧披露后执行）。文件级不可用时：strict →
    MutationSelectionError（fail-loud），非 strict 透传 file_sel。"""
    root = str(Path(project_root).resolve())
    want = {int(l) for l in lines}
    file_sel = file_selection or resolve_selection(
        root, target_file, strict=strict, renew=False)
    if file_sel.get("source") != "runtime_mapping" or file_sel.get("zero_ref"):
        return file_sel
    doc, rel = _line_group_load(root, target_file, file_sel)
    folded, lookup, per_line = _line_folded_facts(root, rel, want, doc)
    names: set[str] = set()
    for scripts in per_line.values():
        names |= scripts
    no_mapped = sorted(ln for ln in want if not per_line.get(ln))
    by_name = _test_scripts_by_name(root)
    scripts, ambiguous = _resolve_script_paths(by_name, names)
    if ambiguous:
        raise MutationSelectionError("ambiguous_test_names",
                                     str(sorted(ambiguous)[:5]))
    tests_allow = _line_tests_allow(doc, rel, lookup)
    base = {"no_mapped_tests": no_mapped, "lines": sorted(want),
            "mapping": file_sel.get("mapping"), "zero_ref": False,
            "ambiguous_names": [],
            "tests_allow": tests_allow,
            "folded_lines": {str(ln): folded[ln] for ln in sorted(want)
                             if ln in folded and folded[ln] != ln}}
    if not scripts:
        return {**base, "source": "no_mapped_tests",
                "reason": "line_has_no_mapped_tests", "tests": [],
                "tests_glob": None}
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        raise MutationSelectionError("selection_materialize_failed",
                                     str(e)) from e
    return {**base, "source": "line_mapping", "reason": "line_mapping_fresh",
            "tests": scripts, "tests_glob": sel_dir}

def _fn_group_load(root, target_file, file_sel) -> tuple:
    """runtime_mapping 守卫（S2.2）+ 映射装载与 rel 解析（fn 面）。"""
    path = (file_sel.get("mapping") or {}).get("path")
    if not path:
        raise MutationSelectionError(
            "selection_metadata_inconsistent",
            "function: source=runtime_mapping without a resolved map path "
            "— refusing to re-guess the default attribution map")
    try:
        doc = load_map(path)
        rel = _file_rel(root, target_file)
    except (SelectionError, ValueError) as e:
        raise MutationSelectionError("function_selection_load_failed",
                                     str(e)) from e
    return doc, rel


def resolve_function_selection(project_root: str | Path, target_file: str,
                               fid: str,
                               file_selection: dict | None = None,
                               strict: bool = True) -> dict:
    """fn 级选面：fn 命中 → function_mapping；未命中 → 文件级回退
    （file_fallback，披露 function_not_in_mapping）；文件级不可用 →
    fail-loud（全脸仅显式审计开关）。"""
    root = str(Path(project_root).resolve())
    file_sel = file_selection or resolve_selection(
        root, target_file, strict=strict, renew=False)
    if file_sel.get("source") != "runtime_mapping" or file_sel.get("zero_ref"):
        return file_sel                      # 零引用终态 / 不可用（strict 已抛）
    doc, rel = _fn_group_load(root, target_file, file_sel)
    scripts, ambiguous = function_tests(root, doc, rel, fid)
    if ambiguous:
        raise MutationSelectionError("ambiguous_test_names",
                                     str(sorted(ambiguous)[:5]))
    if not scripts:
        out = dict(file_sel)
        out.update({"source": "file_fallback",
                    "reason": "function_not_in_mapping",
                    "function_id": fid,
                    "tests": file_sel.get("tests") or [],
                    "tests_glob": file_sel.get("tests_glob")})
        return out
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        raise MutationSelectionError("selection_materialize_failed",
                                     str(e)) from e
    return {"source": "function_mapping", "reason": "function_mapping_fresh",
            "function_id": fid, "tests": scripts, "tests_glob": sel_dir,
            "zero_ref": False, "mapping": file_sel.get("mapping"),
            "ambiguous_names": []}


# SEE-1772 §SPEC-007 I16：建图事件词表公开判定（入口不再手写）。
_MAP_BUILD_ACTIONS = ("generate", "rebuild")


def is_map_built_from_events(events: list) -> bool:
    """events 中是否有 action ∈ ("generate", "rebuild") 的建图事件。"""
    return any(e.get("action") in _MAP_BUILD_ACTIONS for e in events)
