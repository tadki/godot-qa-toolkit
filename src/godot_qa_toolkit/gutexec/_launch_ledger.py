"""统一层拉起账（SEE-1705 §SPEC-004 G6）：engine 三个拉起原语的记账
接缝，私有拆分守 engine.py ≤800 行纪律。

开关：``GQT_G6_LEDGER`` 指向账文件。开关不在时全链路零写入、零行为
差异（只读环境，引擎子进程 env 不变）；在位时每次拉起先落 attempt、
启动结果出来后落 result（launched=true/false）——对账（reconcile_g6）
只要求 launched=true 的 attempt 有引擎账对应，拉起失败（进程没起来）
不留「统一层多一条」假违规；超时（进程已起）按 launched=true。
"""

from __future__ import annotations

import json
import os
import sys
import time
from .env_config import env_get


def ledger_path() -> "str | None":
    return env_get("GQT_G6_LEDGER") or None


def _caller_module() -> str:
    """发起模块：调用栈中第一个非 gutexec 模块（统一层自身不算发起方）。"""
    import inspect

    frame = inspect.currentframe()
    try:
        seen_gutexec = False
        while frame is not None:
            mod = frame.f_globals.get("__name__", "")
            if mod.startswith("godot_qa_toolkit.gutexec"):
                seen_gutexec = True
            elif seen_gutexec:
                return mod
            frame = frame.f_back
        return "unknown"
    finally:
        del frame


def _emit(doc: dict) -> None:
    path = ledger_path()
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, ensure_ascii=False,
                                separators=(",", ":")) + "\n")
    except OSError as e:
        # 写失败不得改变拉起行为；stderr 点名不静默（静默会把 G6 假违规
        # 的真因盖住——SEE-1705 Code Review LOW）。
        print(f"gqt: G6 launch ledger write failed ({path}): {e}",
              file=sys.stderr)


def begin(argv: list) -> "dict | None":
    """拉起 attempt 账（开关不在 → None，全链路零开销）。"""
    if not ledger_path():
        return None
    doc = {"event": "attempt", "id": f"{os.getpid()}-{time.time_ns()}",
           "argv": [str(a) for a in argv], "pid": os.getpid(),
           "ppid": os.getppid(), "module": _caller_module()}
    _emit(doc)
    return doc


def end(token: "dict | None", launched: bool) -> None:
    """启动结果账：launched=false（进程没起来）的 attempt 由对账豁免。"""
    if token is None:
        return
    _emit({"event": "result", "id": token["id"], "launched": launched})
