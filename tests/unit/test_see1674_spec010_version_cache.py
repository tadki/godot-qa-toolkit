"""SEE-1674 M2 §SPEC-010 ① — 版本探测并入同源缓存。

判据（秒级、快车道 stub）：
- 同进程内 _inject_toolchain 连续两次 plan 构建只拉起 1 次 `--version`；
  产物 toolchain 段逐字节一致；
- mtime 变化必须重新解析；
- 只缓存可用探测（rc=0 且 stdout 非空）；--version 失败（子进程异常 /
  rc≠0 / 空输出）时各站点失败语义不变且探测不新增缓存——下一次调用会
  重新探测（M11 复核口径）；
- identity（godot_version_string，V1）与 instrument（_inject_toolchain，V3）
  共享同一缓存：全进程合计只拉起 1 次。
"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.measurement.instrument import _inject_toolchain
from godot_qa_toolkit.mutation import identity
from godot_qa_toolkit.mutation.identity import (
    godot_version_probe,
    godot_version_string,
)


def _fake_godot(tmp_path: Path, version: str = "4.6.2-fake-stub") -> Path:
    binp = tmp_path / "godot"
    binp.write_text(f"#!/bin/sh\necho {version}\n", encoding="utf-8")
    binp.chmod(0o755)
    return binp


@pytest.fixture(autouse=True)
def _clear_version_caches():
    identity._VERSION_CACHE.clear()
    identity._VERSION_PROBE_CACHE.clear()
    yield
    identity._VERSION_CACHE.clear()
    identity._VERSION_PROBE_CACHE.clear()


class _CountingRun:
    """identity.subprocess.run 计数包装（其余调用照实透传）。"""

    def __init__(self, monkeypatch):
        self.count = 0
        self.argvs = []
        real = identity.subprocess.run

        def counting(*a, **k):
            self.count += 1
            self.argvs.append(list(a[0]) if a else [])
            return real(*a, **k)

        monkeypatch.setattr(identity.subprocess, "run", counting)


class TestProbeCacheSharing:
    def test_two_plan_builds_spawn_version_once(self, tmp_path, monkeypatch):
        """同一进程两次 plan 构建（_inject_toolchain×2）只拉起 1 次
        --version；两次产出的 toolchain 段逐字节一致。"""
        binp = _fake_godot(tmp_path)
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        counter = _CountingRun(monkeypatch)
        recipe0 = {"toolchain": {"godot_version": "orig"}}
        r1 = _inject_toolchain(tmp_path, recipe0)
        r2 = _inject_toolchain(tmp_path, recipe0)
        assert counter.count == 1, "同进程第二次构建必须命中缓存"
        assert r1["toolchain"] == r2["toolchain"], "toolchain 段逐字节一致"
        assert r1["toolchain"]["godot_version"] == "4.6.2-fake-stub"
        assert r1["recipe_hash"] == r2["recipe_hash"]

    def test_identity_and_instrument_share_one_probe(self, tmp_path,
                                                     monkeypatch):
        """V1（godot_version_string）与 V3（_inject_toolchain）共用同源
        缓存：合计只拉起 1 次 --version，且取值各按自身口径派生。"""
        binp = _fake_godot(tmp_path)
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        counter = _CountingRun(monkeypatch)
        v = godot_version_string(str(binp))
        recipe = _inject_toolchain(tmp_path, {"toolchain": {}})
        assert counter.count == 1, "两个站点共享一次探测"
        assert v == "4.6.2-fake-stub"  # V1：stdout 全文 strip
        assert recipe["toolchain"]["godot_version"] == "4.6.2-fake-stub" \
            # V3：首行（同值）

    def test_mtime_change_reprobes(self, tmp_path, monkeypatch):
        """二进制内容（mtime_ns）变化必须重新解析——缓存键含 mtime。"""
        binp = _fake_godot(tmp_path, "4.6.2-fake-stub")
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        counter = _CountingRun(monkeypatch)
        _inject_toolchain(tmp_path, {"toolchain": {}})
        binp.write_text("#!/bin/sh\necho 4.7.0-fake-stub\n", encoding="utf-8")
        r2 = _inject_toolchain(tmp_path, {"toolchain": {}})
        assert counter.count == 2, "mtime 漂移必须重新探测"
        assert r2["toolchain"]["godot_version"] == "4.7.0-fake-stub"

    def test_probe_failure_not_cached(self, tmp_path, monkeypatch):
        """探测失败（子进程异常）不新增缓存：连续两次调用各付一次探测，
        各站点失败语义不变（V3 保持原值、V1 落 unresolved 兜底）。"""
        binp = _fake_godot(tmp_path)
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        counter = _CountingRun(monkeypatch)

        def boom(*a, **k):
            counter.count += 1
            counter.argvs.append(list(a[0]) if a else [])
            raise subprocess.TimeoutExpired(cmd=a[0], timeout=30)

        monkeypatch.setattr(identity.subprocess, "run", boom)
        recipe = {"toolchain": {"godot_version": "orig-value"}}
        r1 = _inject_toolchain(tmp_path, recipe)
        r2 = _inject_toolchain(tmp_path, recipe)
        assert counter.count == 2, "失败不缓存：第二次必须重新探测"
        assert r1["toolchain"]["godot_version"] == "orig-value"
        assert r2["toolchain"]["godot_version"] == "orig-value"
        assert godot_version_string(str(binp)).startswith("unresolved:")

    def test_rc_nonzero_splits_site_semantics(self, tmp_path, monkeypatch):
        """rc≠0 但 stdout 非空：V1 保持既有语义（rc 不参与判定，取 stdout
        全文）；V3 保持既有语义（rc 门不过 → 保持原值）。该探测不可用、
        不得缓存——下一次调用重新探测（§SPEC-010「探测失败不新增缓存」，
        M11 复核缺口）。"""
        binp = tmp_path / "godot"
        binp.write_text("#!/bin/sh\necho 1.0-weird-rc\nexit 3\n",
                        encoding="utf-8")
        binp.chmod(0o755)
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        counter = _CountingRun(monkeypatch)
        recipe = {"toolchain": {"godot_version": "orig-value"}}
        r = _inject_toolchain(tmp_path, recipe)
        assert counter.count == 1
        assert r["toolchain"]["godot_version"] == "orig-value", \
            "V3 rc 门：失败保持原值"
        assert godot_version_string(str(binp)) == "1.0-weird-rc", \
            "V1 既有语义：stdout 非空即取（rc 不参与）"
        assert identity._VERSION_PROBE_CACHE == {}, \
            "rc≠0 的探测不得进缓存"
        _inject_toolchain(tmp_path, recipe)
        assert counter.count == 3, "不可用探测不缓存：下次调用重新探测"

    def test_empty_stdout_keeps_original_and_unresolved(self, tmp_path,
                                                        monkeypatch):
        """rc=0 空输出：V3 保持原值，V1 落 unresolved 兜底（同一次探测）；
        空输出探测不可用、不得缓存——下一次调用重新探测。"""
        binp = tmp_path / "godot"
        binp.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        binp.chmod(0o755)
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        counter = _CountingRun(monkeypatch)
        recipe = {"toolchain": {"godot_version": "orig-value"}}
        r = _inject_toolchain(tmp_path, recipe)
        assert r["toolchain"]["godot_version"] == "orig-value"
        assert godot_version_string(str(binp)).startswith("unresolved:")
        assert identity._VERSION_PROBE_CACHE == {}, \
            "空输出的探测不得进缓存"
        _inject_toolchain(tmp_path, recipe)
        assert counter.count == 3, "不可用探测不缓存：下次调用重新探测"

    def test_probe_cache_keyed_by_path_and_mtime(self, tmp_path):
        """缓存键 = (path, mtime_ns)：同 path 不同 mtime 互不命中。"""
        binp = _fake_godot(tmp_path)
        assert godot_version_probe(str(binp)) is not None
        first = godot_version_probe(str(binp))
        binp.write_text("#!/bin/sh\necho 9.9.9\n", encoding="utf-8")
        second = godot_version_probe(str(binp))
        assert first[1].strip() == "4.6.2-fake-stub"
        assert second[1].strip() == "9.9.9"
