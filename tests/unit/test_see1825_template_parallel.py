"""SEE-1825 实现批 B：attr 模板并行准备（执行器可注入）判别单测。

钉住：
- 默认（未设 GQT_TEMPLATE_PARALLEL_WORKERS 或 0）串行路径行为不变；
- 注入执行器工厂 + workers>0 → 工厂收到 workers、单测进程内完成、
  不派生子进程；结果集与串行一致（逐文件隔离与披露语义不变）；
- 单文件解析失败逐文件隔离：该文件不入结果、stderr 具名披露、其余
  文件照常；执行器层异常同样隔离为披露；
- 不存在的目标文件静默跳过（与原实现一致）。
"""
import os
import sys
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement import increment_runner as ir


class FakeExecutor:
    """进程内串行执行器（单测不派生子进程）。"""

    def __init__(self, max_workers):
        self.max_workers = max_workers
        self.submitted = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def submit(self, fn, *args):
        self.submitted += 1
        return _FakeFuture(fn(*args))


class _FakeFuture:
    def __init__(self, value):
        self._v = value

    def result(self):
        return self._v


def _seed_root(tmp_path, names=("a.gd", "b.gd")):
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    for n in names:
        (root / "systems" / n).write_text("extends Node\n", encoding="utf-8")
    return root


def _fake_entry(root, rel, src, src_sha, recipe, algo, causal):
    return ("TPL", ["l1"], {"b": [1]}, {"reg": rel})


def _install_fake_entry(monkeypatch):
    monkeypatch.setattr(ir, "_attr_template_entry", _fake_entry)


def _run(root, monkeypatch):
    return ir.prepare_attr_templates(
        root, [str(root / "systems" / "a.gd"), str(root / "systems" / "b.gd")],
        {"recipe_hash": "rh"}, causal=False)


def test_serial_default_unchanged(tmp_path, monkeypatch):
    _install_fake_entry(monkeypatch)
    monkeypatch.delenv("GQT_TEMPLATE_PARALLEL_WORKERS", raising=False)
    root = _seed_root(tmp_path)
    out = _run(root, monkeypatch)
    assert sorted(out) == ["systems/a.gd", "systems/b.gd"]
    assert out["systems/a.gd"]["template"] == "TPL"


def test_injected_factory_gets_workers_and_same_result(tmp_path, monkeypatch):
    _install_fake_entry(monkeypatch)
    monkeypatch.setenv("GQT_TEMPLATE_PARALLEL_WORKERS", "3")
    seen = {}
    def _factory(w):
        seen["w"] = w
        return FakeExecutor(w)

    monkeypatch.setattr(ir, "_TEMPLATE_EXECUTOR_FACTORY", _factory)
    root = _seed_root(tmp_path)
    out = _run(root, monkeypatch)
    assert seen["w"] == 3
    assert sorted(out) == ["systems/a.gd", "systems/b.gd"]


def test_missing_factory_falls_back_serial(tmp_path, monkeypatch):
    _install_fake_entry(monkeypatch)
    monkeypatch.setenv("GQT_TEMPLATE_PARALLEL_WORKERS", "4")
    monkeypatch.setattr(ir, "_TEMPLATE_EXECUTOR_FACTORY", None)
    root = _seed_root(tmp_path)
    out = _run(root, monkeypatch)
    assert sorted(out) == ["systems/a.gd", "systems/b.gd"]


def test_per_file_isolation_discloses_and_skips(tmp_path, monkeypatch, capsys):
    def boom(root, rel, src, src_sha, recipe, algo, causal):
        if rel.endswith("b.gd"):
            raise ValueError("parse exploded")
        return ("TPL", [], {}, {})

    monkeypatch.setattr(ir, "_attr_template_entry", boom)
    monkeypatch.delenv("GQT_TEMPLATE_PARALLEL_WORKERS", raising=False)
    root = _seed_root(tmp_path)
    out = _run(root, monkeypatch)
    assert sorted(out) == ["systems/a.gd"]
    err = capsys.readouterr().err
    assert "increment attr template skipped for systems/b.gd" in err
    assert "ValueError: parse exploded" in err


def test_executor_level_exception_isolated(tmp_path, monkeypatch, capsys):
    class ExplodingExecutor(FakeExecutor):
        def submit(self, fn, *args):
            if "b.gd" in str(args):
                raise RuntimeError("pool lost task")
            return super().submit(fn, *args)

    _install_fake_entry(monkeypatch)
    monkeypatch.setenv("GQT_TEMPLATE_PARALLEL_WORKERS", "2")
    monkeypatch.setattr(ir, "_TEMPLATE_EXECUTOR_FACTORY",
                        lambda w: ExplodingExecutor(w))
    root = _seed_root(tmp_path)
    out = _run(root, monkeypatch)
    assert "systems/a.gd" in out
    err = capsys.readouterr().err
    assert "systems/b.gd" in err
    assert "systems/a.gd" in out


def test_missing_file_silently_skipped(tmp_path, monkeypatch):
    _install_fake_entry(monkeypatch)
    monkeypatch.delenv("GQT_TEMPLATE_PARALLEL_WORKERS", raising=False)
    root = _seed_root(tmp_path, names=("a.gd",))
    out = ir.prepare_attr_templates(
        root, [str(root / "systems" / "a.gd"), str(root / "systems" / "gone.gd")],
        {"recipe_hash": "rh"}, causal=False)
    assert sorted(out) == ["systems/a.gd"]


def test_bad_env_value_falls_back_serial(tmp_path, monkeypatch):
    _install_fake_entry(monkeypatch)
    monkeypatch.setenv("GQT_TEMPLATE_PARALLEL_WORKERS", "notanint")
    root = _seed_root(tmp_path)
    out = _run(root, monkeypatch)
    assert sorted(out) == ["systems/a.gd", "systems/b.gd"]


def test_shared_templates_once_wires_perf_pool_factory(tmp_path, monkeypatch):
    import godot_qa_toolkit.gutexec._perf_run as _perf_run
    import godot_qa_toolkit.measurement.renew_exec as renew_exec

    seen = {}
    monkeypatch.setattr(ir, "set_template_executor_factory",
                        lambda f: seen.__setitem__("factory", f))
    monkeypatch.setattr(ir, "prepare_attr_templates",
                        lambda root, targets, recipe, causal: {})
    monkeypatch.setenv("GQT_TEMPLATE_PARALLEL_WORKERS", "2")
    monkeypatch.setattr(ir, "TEMPLATE_PARALLEL_MIN_FILES", 1)
    renew_exec.shared_templates_once(str(tmp_path), ["res://a.gd"], {"recipe_hash": "r"})
    fq = getattr(seen["factory"], "__qualname__", "")
    assert "budgeted_pool_factory" in fq
    assert seen["factory"] is not _perf_run.attr_template_process_pool
    monkeypatch.setenv("GQT_TEMPLATE_PARALLEL_WORKERS", "0")
    renew_exec.shared_templates_once(str(tmp_path), ["res://a.gd"], {"recipe_hash": "r"})
    assert seen["factory"] is None


def test_shared_templates_once_below_threshold_serial(tmp_path, monkeypatch):
    import godot_qa_toolkit.measurement.renew_exec as renew_exec

    seen = {}
    monkeypatch.setattr(ir, "set_template_executor_factory",
                        lambda f: seen.__setitem__("factory", f))
    monkeypatch.setattr(ir, "prepare_attr_templates",
                        lambda root, targets, recipe, causal: {})
    monkeypatch.delenv("GQT_TEMPLATE_PARALLEL_WORKERS", raising=False)
    monkeypatch.setattr(ir, "TEMPLATE_PARALLEL_MIN_FILES", 200)
    renew_exec.shared_templates_once(str(tmp_path), ["res://a.gd"], {"recipe_hash": "r"})
    assert seen["factory"] is None
