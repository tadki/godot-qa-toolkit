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

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.measurement.instrument import _inject_toolchain
from godot_qa_toolkit.gutexec import version_probe as identity
from godot_qa_toolkit.gutexec.version_probe import (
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


class TestProbeSiteSemantics:
    def test_v3_takes_first_line_of_multiline_stdout(self, tmp_path,
                                                     monkeypatch):
        """硬化钉：V3（_inject_toolchain）口径 = stdout 首行——多行输出时
        不得把全文写进 recipe；V1 同一探测仍取全文（两站点口径各异）。"""
        binp = tmp_path / "godot"
        binp.write_text(
            "#!/bin/sh\necho 4.6.2-fake-stub\necho second-line-junk\n",
            encoding="utf-8")
        binp.chmod(0o755)
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        r = _inject_toolchain(tmp_path, {"toolchain": {}})
        assert r["toolchain"]["godot_version"] == "4.6.2-fake-stub", \
            "V3 必须取 stdout 首行，不得落多行全文"
        assert godot_version_string(str(binp)) \
            == "4.6.2-fake-stub\nsecond-line-junk", \
            "V1 既有语义：stdout 全文 strip"

    def test_site_timeouts_reach_probe_v1_30_v3_60(self, tmp_path,
                                                   monkeypatch):
        """硬化钉：站点超时契约逐位保持——V1（identity）以 30s 探测、
        V3（instrument）以 60s 探测，各自显式下传（§SPEC-010 各站点
        超时语义不动；缓存在场时零子进程、超时不适用）。"""
        binp = _fake_godot(tmp_path)
        monkeypatch.setenv("GQT_GODOT_BIN", str(binp))
        seen: list = []
        real_run = identity.subprocess.run

        def recording(*a, **k):
            seen.append(k.get("timeout"))
            return real_run(*a, **k)

        monkeypatch.setattr(identity.subprocess, "run", recording)
        _inject_toolchain(tmp_path, {"toolchain": {}})  # V3 → 60s
        identity._VERSION_PROBE_CACHE.clear()
        identity._VERSION_CACHE.clear()
        godot_version_string(str(binp))  # V1 → 30s
        assert seen == [60, 30], \
            f"站点超时必须 V1=30s、V3=60s 显式下传: {seen}"

    def test_probe_cache_keyed_by_path_two_binaries_same_mtime(
            self, tmp_path):
        """硬化钉：缓存键含二进制路径——两个不同二进制（不同版本输出）
        同一 mtime_ns 互不命中，不得串值。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        a = _fake_godot(d1, "4.6.2-fake-stub")
        b = _fake_godot(d2, "5.0.0-fake-stub")
        os.utime(a, ns=(1_000_000_000, 1_000_000_000))
        os.utime(b, ns=(1_000_000_000, 1_000_000_000))
        ra = godot_version_probe(str(a))
        rb = godot_version_probe(str(b))
        assert ra[1].strip() == "4.6.2-fake-stub"
        assert rb[1].strip() == "5.0.0-fake-stub", \
            "不同路径的同 mtime 二进制不得命中同一缓存条目"
        keys = set(identity._VERSION_PROBE_CACHE)
        assert len(keys) == 2, f"两个二进制必须各占一条缓存: {keys}"
