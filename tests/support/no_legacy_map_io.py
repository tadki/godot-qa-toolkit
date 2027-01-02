"""Test-side runtime blocker for legacy monolithic map IO and legacy functions.

Enabled only when `GQT_NO_LEGACY_MAP_IO=1` (loaded by root `tests/conftest.py`).
Blocks `attribution-map.json` (plus lock/atomic-temp siblings) IO and replaces
the 6 legacy load/projection functions with raising stubs (and sweeps already
loaded module global aliases). Never inspects caller identity.
"""

from __future__ import annotations

import builtins
import io
import os
import sys

__all__ = ["LegacyMapIOBlockedError", "install"]


class LegacyMapIOBlockedError(AssertionError):
    """Raised when legacy map IO or legacy map functions run under GQT_NO_LEGACY_MAP_IO=1."""


_LEGACY_BASENAME = "attribution-map.json"
_TARGETS = (
    ("godot_qa_toolkit.attrmap.map_source", ("load_map", "_load_map_doc", "read_map_doc_soft")),
    ("godot_qa_toolkit.attrmap.ledger_projection", ("export_legacy_map", "project_legacy_doc", "project_tables")),
)
_STATE = {"installed": False, "saved": {}}


def _is_legacy_target_path(raw) -> bool:
    if raw is None or isinstance(raw, int):
        return False
    try:
        s = os.fspath(raw)
    except TypeError:
        return False
    if isinstance(s, bytes):
        s = os.fsdecode(s)
    base = os.path.basename(os.path.normpath(s))
    return (base == _LEGACY_BASENAME
            or base.startswith(_LEGACY_BASENAME + ".")
            or base.startswith("." + _LEGACY_BASENAME + "."))


def _wrap_open(fn, label: str):
    def _wrapped(file, *args, **kwargs):
        if _is_legacy_target_path(file):
            raise LegacyMapIOBlockedError(
                f"legacy map file IO forbidden via {label} (GQT_NO_LEGACY_MAP_IO=1): {file}")
        return fn(file, *args, **kwargs)
    return _wrapped


def _wrap_two_path(fn, label: str):
    def _wrapped(src, dst, *args, **kwargs):
        if _is_legacy_target_path(src) or _is_legacy_target_path(dst):
            raise LegacyMapIOBlockedError(
                f"legacy map file IO forbidden via {label} (GQT_NO_LEGACY_MAP_IO=1): {src} -> {dst}")
        return fn(src, dst, *args, **kwargs)
    return _wrapped


def _make_stub(func_name: str):
    def _blocked(*_args, **_kwargs):
        raise LegacyMapIOBlockedError(
            f"{func_name} is forbidden (GQT_NO_LEGACY_MAP_IO=1)")
    return _blocked


def install() -> None:
    """Idempotently install file IO wrappers and the 6 raising function stubs."""
    if _STATE["installed"]:
        return
    _STATE["installed"] = True

    saved = _STATE["saved"]
    for holder, label, wrap in (
        (builtins, "builtins.open", _wrap_open),
        (io, "io.open", _wrap_open),
        (os, "os.open", _wrap_open),
        (os, "os.replace", _wrap_two_path),
        (os, "os.rename", _wrap_two_path),
        (os, "os.link", _wrap_two_path),
    ):
        attr = label.split(".", 1)[1]
        orig = vars(holder).get(attr)
        if callable(orig):
            saved[f"io:{holder.__name__}.{attr}"] = orig
            setattr(holder, attr, wrap(orig, label))

    import importlib

    pairs = []
    by_orig_id = {}
    for mod_name, names in _TARGETS:
        try:
            mod_obj = importlib.import_module(mod_name)
        except ImportError:
            continue
        for sym in names:
            orig = vars(mod_obj).get(sym)
            if not callable(orig) or getattr(orig, "__is_legacy_blocked_stub__", False):
                continue
            stub = _make_stub(sym)
            stub.__is_legacy_blocked_stub__ = True
            pairs.append((mod_obj, sym, stub))
            by_orig_id[id(orig)] = stub
            saved[f"fn:{mod_name}.{sym}"] = orig

    for mod in list(sys.modules.values()):
        if mod is None:
            continue
        ns = getattr(mod, "__dict__", None)
        if not isinstance(ns, dict):
            continue
        for key, val in list(ns.items()):
            rep = by_orig_id.get(id(val))
            if rep is not None:
                ns[key] = rep

    for mod_obj, sym, stub in pairs:
        vars(mod_obj)[sym] = stub
