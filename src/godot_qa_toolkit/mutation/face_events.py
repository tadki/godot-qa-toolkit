"""SEE-1726 §SPEC-002 — 本次 prepare 的测试面变更证据（run-local）。

证据唯一出处 = prepare 前的 map ``tests_face`` 与当前树的差异（``new`` /
``changed``）。只认定实际属于 GUT 执行面的文件（``.gd`` 脚本含 ``func
test_``）；helper/mock 等 tests-face 漂移只进披露桶、不进优先组。事件仅在
进程内传递（``record_prepare_events`` / ``current_events``），**永不落盘**、
不写入 resume verdict/cache（§SPEC-005）。调度消费点（runner）只读本面，
不依据续新后的当前 tests-face 猜测。
"""

from __future__ import annotations

from . import map_contract as _mc

import re
from pathlib import Path

_GUT_TEST_FUNC_RE = re.compile(r"(?m)^\s*func\s+test_\w*\s*\(")

_PREPARE_EVENTS: dict = {}


def is_gut_test_script(path: Path) -> bool:
    """GUT 执行面判定：.gd 且含至少一个 ``func test_``（GUT 只收集此前缀）。"""
    if path.suffix != ".gd":
        return False
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(_GUT_TEST_FUNC_RE.search(text))


def capture_changed_test_events(project_root: str, doc: dict | None,
                                files: list[str] | None = None) -> dict:
    """prepare 对账：旧 map ``tests_face`` vs 当前树 → 事件分桶。

    map 缺席 / tests_face 损坏 / 非 dict → {}（确定性回退，不推断变更）。"""
    if not isinstance(doc, dict):
        return {}
    base = doc.get("tests_face")
    if not isinstance(base, dict):
        return {}
    from .coverlink import current_tests_face
    try:
        current = current_tests_face(project_root)
    except Exception:  # noqa: BLE001 — 探测失败按无证据（不猜测）
        return {}
    root = Path(project_root)
    new_tests: list[str] = []
    changed_tests: list[str] = []
    helper_changed: list[str] = []
    for rel in sorted(set(base) | set(current)):
        bucket = _classify_change(root, rel, base.get(rel), current.get(rel))
        if bucket == "test_new":
            new_tests.append(rel)
        elif bucket == "test_changed":
            changed_tests.append(rel)
        elif bucket == "helper":
            helper_changed.append(rel)
    return _events_doc(new_tests, changed_tests, helper_changed)


def _classify_change(root: Path, rel: str, old, now) -> str | None:
    """单文件漂移分桶：new/changed（GUT 执行面）| helper | None（不优先）。"""
    if old == now or now is None:
        return None  # 未变 / 已删（删除不优先）
    if not is_gut_test_script(root / rel):
        return "helper"
    return "test_new" if old is None else "test_changed"


def _events_doc(new_tests: list[str], changed_tests: list[str],
                helper_changed: list[str]) -> dict:
    """分桶 → 事件字典（空桶不落键；无证据 = 空字典）。"""
    events: dict = {}
    for key, bucket in (("test_new", new_tests),
                        ("test_changed", changed_tests),
                        ("helper_changed", helper_changed)):
        if bucket:
            events[key] = bucket
    return events


def changed_test_events_res(events: dict | None) -> set[str]:
    """事件 → res 路径集合（test_new ∪ test_changed）。"""
    if not isinstance(events, dict):
        return set()
    out: set[str] = set()
    for rel in (events.get("test_new") or []) + (events.get("test_changed") or []):
        if isinstance(rel, str) and rel:
            out.add(rel if rel.startswith("res://") else f"res://{rel}")
    return out


def record_prepare_events(events: dict | None) -> None:
    """prepare 段登记本次事件（同进程 run-local；同类事件按并集合并不覆盖）。

    同一 run 内可能有多段 prepare（gate 早续新 + 主准备链）：先到的真实
    变更证据不得被后段的空结果抹掉；跨 run 由入口 `reset_prepare_events`
    从零（本面永不落盘）。"""
    global _PREPARE_EVENTS
    if not events:
        return
    merged = dict(_PREPARE_EVENTS)
    for key, values in events.items():
        bucket = list(merged.get(key) or [])
        for v in values or []:
            if v not in bucket:
                bucket.append(v)
        merged[key] = bucket
    _PREPARE_EVENTS = merged


def current_events() -> dict:
    """当前 run 的 prepare 事件快照（深副本，调度只读）。

    列表复制：调用方/子进程装载方对快照的任何改动都不能回写本模块态。"""
    return {k: list(v) for k, v in _PREPARE_EVENTS.items()}


def load_prepare_events(events: dict | None) -> None:
    """以给定快照整体替换本进程事件态（子进程 worker 装载 payload 用）。"""
    global _PREPARE_EVENTS
    _PREPARE_EVENTS = {k: list(v) for k, v in (events or {}).items()}


def use_prepare_events(events: dict | None):
    """上下文管理器：装载快照执行，退出恢复调用前态（worker 不跨任务泄漏）。

    `events=None` 等价空快照——显式清空，保证上一段事件（fork 继承或
    前一个任务）不会影响本次调度。"""
    from contextlib import contextmanager

    @contextmanager
    def _cm():
        prev = current_events()
        load_prepare_events(events)
        try:
            yield
        finally:
            load_prepare_events(prev)

    return _cm()


def current_changed_res() -> set[str]:
    return changed_test_events_res(_PREPARE_EVENTS)


def reset_prepare_events() -> None:
    global _PREPARE_EVENTS
    _PREPARE_EVENTS = {}


def warm_map_if_enabled(project_root: str, files: list[str],
                        timeout_s: "int | None" = None,
                        outcome_sink: "dict | list | None" = None,
                        do_prewarm: bool = False,
                        swallow_prewarm_errors: bool = False) -> None:
    from .truth_select import mode as _map_mode

    if _map_mode() == "off":
        return
    if do_prewarm:
        from .executor import prewarm_import

        if swallow_prewarm_errors:
            try:
                prewarm_import(project_root)
            except Exception as e:  # noqa: BLE001 — LOW-5 预热失败不打破
                print(f"prewarm flow error (before refresh): {e}",
                      file=__import__("sys").stderr)
        else:
            prewarm_import(project_root)
    _refresh = _mc.refresh
    outcome_refresh = (
        _refresh(project_root, files)
        if timeout_s is None
        else _refresh(project_root, files, timeout_s=timeout_s))
    if outcome_sink is not None:
        outcome_sink.append(outcome_refresh)


# SEE-1772 §SPEC-007 I4：并行度披露投影公开单源（mutation success
# summary 与 measure map-update summary 共用）。emit_slots_always 表达
# 两调用方的既有差异：map-update 恒写全局槽两键，mutation 仅在有
# parallelism 时写。键集合与写入顺序与两份内联版逐字相同。
def project_parallelism_keys(summary: dict, outcome: dict,
                             emit_slots_always: bool = False) -> None:
    parallelism = outcome.get("parallelism") or {}
    if not parallelism and not emit_slots_always:
        return
    if parallelism:
        summary["shard_width"] = parallelism.get("shard_width")
        summary["shard_width_source"] = parallelism.get("shard_width_source")
        summary["gherkin_shards"] = parallelism.get("gherkin_shards")
        summary["gherkin_shards_source"] = parallelism.get(
            "gherkin_shards_source")
    _slots, _slots_source = _mc.resolve_global_godot_slots()
    summary["global_godot_slots"] = _slots
    summary["global_godot_slots_source"] = _slots_source
