"""SEE-1825 D-013 返工 §SPEC-043：feature 臂并发分片的私有套件目录隔离。

并发 feature 分片的腿级 token 形如 ``f"{uuid}_{leg_id}"``；套件目录 token
必须对**完整**字符串派生——对同一条腿稳定、跨腿互不相同、满足
``create_suite_dir`` 的字符集与长度校验。旧 ``run_uuid[:12]`` 截断把各腿
截成同名前缀，并发创建 `File exists` 相撞；退回截断写法时本文件判别测试
必红。非账本既有调用方（一次性 run_uuid 单腿）行为不变。全部公开入口，
零真机零私引。
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from godot_qa_toolkit.gherkin import suite as ghs
from godot_qa_toolkit.measurement import increment_runner as ir

_TOKEN_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _leg_tokens(n: int) -> list:
    """模拟并发分片：同一 run uuid + 不同腿号（前缀远超 12 字符）。"""
    base = "0f2e1d3c-4b5a-4987-8c7d-6e5f4a3b2c1d"
    return [f"{base}_leg{i}" for i in range(n)]


def test_tokens_distinct_stable_and_valid():
    """跨腿互不相同、对同一条腿稳定、满足 create_suite_dir 合法性口径。"""
    tokens = _leg_tokens(8)
    derived = [ir.suite_dir_token(t) for t in tokens]
    assert len(set(derived)) == len(derived), \
        "并发分片的套件目录 token 不得相撞"
    for t in tokens:
        assert ir.suite_dir_token(t) == ir.suite_dir_token(t), "token 必须稳定"
    for d in derived:
        assert _TOKEN_RE.fullmatch(d), f"目录名不合法: {d!r}"
    # 截断写法（旧缺陷）把这些腿全部截成同一前缀——本断言在截断实现下必红
    assert len({t[:12] for t in tokens}) < len(tokens), \
        "夹具前提失效：腿级 token 前 12 字符本应同名（模拟旧截断相撞形态）"


def test_concurrent_leg_suite_creation_no_conflict(tmp_path):
    """并发 feature 分片各建各的私有套件目录：零 `File exists`、互不相同、
    属主标记齐全、清理语义不变。"""
    tokens = _leg_tokens(8)

    def _create(token):
        return ghs.create_suite_dir(
            tmp_path, run_uuid=ir.suite_dir_token(token))

    with ThreadPoolExecutor(max_workers=len(tokens)) as ex:
        dirs = list(ex.map(_create, tokens))
    assert len({str(d) for d in dirs}) == len(tokens)
    for d in dirs:
        assert d.is_dir()
        assert (d / ghs.SUITE_OWNER_MARKER).is_file()
        assert (d / ghs.SUITE_OWNER_MARKER).read_text().strip() == d.name
    for d in dirs:
        ghs.cleanup_suite_dir(d, tmp_path)
    assert not any(d.exists() for d in dirs), "清理后不得残留"


def test_legacy_single_uuid_caller_contract(tmp_path):
    """非账本既有调用方契约：一次性 run_uuid（36 字符 uuid4 形态）单腿——
    目录合法创建、属主标记、清理语义不变；不同 uuid 得不同目录。"""
    from godot_qa_toolkit.coverage.evidence import make_run_uuid

    u1, u2 = make_run_uuid(), make_run_uuid()
    d1 = ghs.create_suite_dir(tmp_path, run_uuid=ir.suite_dir_token(u1))
    assert (d1 / ghs.SUITE_OWNER_MARKER).read_text().strip() == d1.name
    d2 = ghs.create_suite_dir(tmp_path, run_uuid=ir.suite_dir_token(u2))
    assert d1 != d2
    ghs.cleanup_suite_dir(d1, tmp_path)
    ghs.cleanup_suite_dir(d2, tmp_path)
    assert not d1.exists() and not d2.exists()


def test_slot_lease_lifecycle_leaves_zero_suite_dir_residue(tmp_path):
    """持久槽租约结束后 `gherkin/generated/` 零 `.gqt-run-*` 残留（租约内同步
    与本轮套件副本照常可用，租约释放时清空；普通源文件不受影响）。"""
    from godot_qa_toolkit.gutexec import exec_slot

    src = tmp_path / "src"
    live = src / "gherkin" / "generated" / ".gqt-run-live1"
    live.mkdir(parents=True)
    (live / "a.json").write_text("{}", encoding="utf-8")
    (src / "game").mkdir()
    (src / "game" / "ok.gd").write_text("extends Node\n", encoding="utf-8")
    with exec_slot.acquire_exec_slot(str(src), group="test-resid",
                                     pool_size_override=1) as slot:
        slot_root = Path(slot.root)
        exec_slot.sync_slot_tree(str(src), str(slot_root))
        # 租约内本轮套件同步进槽可用（旧链路契约不破坏）
        assert (slot_root / "gherkin" / "generated" / ".gqt-run-live1" / "a.json").is_file()
        assert (slot_root / "game" / "ok.gd").is_file()
        # 租约内槽内自生的套件目录也在释放时被清
        own = slot_root / "gherkin" / "generated" / ".gqt-run-inlease"
        own.mkdir(parents=True)
        (own / "t.gd").write_text("extends GutTest\n", encoding="utf-8")
    gen = slot_root / "gherkin" / "generated"
    leftovers = sorted(p.name for p in gen.glob(".gqt-run-*")) if gen.is_dir() else []
    assert leftovers == [], f"租约释放后槽内不得残留 .gqt-run-*: {leftovers}"
    assert (slot_root / "game" / "ok.gd").is_file(), "普通源文件保留"


def test_slot_lease_acquire_cleans_prior_stale_suite_dirs(tmp_path):
    """上次已死进程遗留的 `.gqt-run-*` 目录在下一次槽租约获得时即回收。"""
    from godot_qa_toolkit.gutexec import exec_slot

    src = tmp_path / "src"
    src.mkdir()
    stale = (src / ".qa-cache" / "gqt-exec-slots" / "test-stale"
             / "slot-0" / "gherkin" / "generated" / ".gqt-run-dead99")
    stale.mkdir(parents=True)
    (stale / "old.gd").write_text("extends GutTest\n", encoding="utf-8")
    with exec_slot.acquire_exec_slot(str(src), group="test-stale",
                                     pool_size_override=1) as slot:
        assert Path(slot.root) == stale.parents[2]
        assert not stale.exists(), "获得租约时槽内陈旧 .gqt-run-* 必须已清理"
