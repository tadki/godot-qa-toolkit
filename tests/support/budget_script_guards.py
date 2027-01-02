"""SEE-1825 §SPEC-073：测量与校准脚本加固的判定纯函数（实现批）。

全部为进程内可判定的纯函数：不派生子进程、不读仓库文件；FS 探测
（硬链计数、软链逃逸清单）由调用方（066/067 脚本）完成并把结果传入。
钉住的不变量见 tests/unit/test_see1825_budget_script_guards.py。
"""
from __future__ import annotations

import os


def _norm(path: str) -> str:
    return os.path.normpath(str(path))


def protected_root_reason(root: str, protected: list) -> "str | None":
    """①永久只读本体保护：``--project-root`` 等于任一本体、位于其内部，
    或本体位于其内部（根过宽，例如把 ``/tmp`` 当复制件）→ 返回具名拒绝
    理由；无关路径返回 ``None``。"""
    rn = _norm(root)
    for p in protected:
        pn = _norm(p)
        if rn == pn:
            return (f"project_root equals protected body {p} "
                    f"(seed/baseline is read-only, never as --project-root)")
        if rn.startswith(pn + os.sep):
            return (f"project_root {rn} is inside protected body {p} "
                    f"(seed/baseline is read-only)")
        if pn.startswith(rn + os.sep):
            return (f"project_root too broad: protected body {p} is inside "
                    f"project_root {rn}")
    return None


def copy_integrity_reason(hardlink_files: int,
                          escaping_links: list) -> "str | None":
    """①复制件完整性：含硬链文件（非普通复制）或含逃逸出复制件的符号
    链接 → 具名拒绝；干净普通复制件返回 ``None``。"""
    if hardlink_files:
        return (f"copy is not a plain copy: {hardlink_files} hardlinked "
                f"file(s) present")
    if escaping_links:
        shown = ", ".join(str(x) for x in list(escaping_links)[:3])
        return (f"copy contains symlink(s) escaping the copy: {shown}"
                + (" ..." if len(escaping_links) > 3 else ""))
    return None


def fixture_notice_lines(auto_built: bool) -> list:
    """②小夹具不得冒充 KOL：066 在 ``--project-root`` 不存在而自动建
    分钟级小夹具时，返回醒目通知行（stderr 与 stdout 摘要都要带）。"""
    if not auto_built:
        return []
    return ["小夹具、非 KOL：--project-root 不存在，已自动构建分钟级小夹具"
            "（本报告为小夹具结果，不得用于 KOL 结论）"]


def source_report_admission_reason(report: dict) -> "str | None":
    """②③067 校准来源闸：来源 066 报告必须 ``root_mode=existing-copy``
    （小夹具/自动夹具来源不得作校准来源）、``ok is True`` 且 ``failures``
    为空；任一不满足返回具名拒绝理由。"""
    mode = report.get("root_mode")
    if mode != "existing-copy":
        return (f"source report root_mode={mode!r} is not 'existing-copy' "
                f"(small-fixture or auto-fixture sources are not valid "
                f"calibration sources)")
    failures = report.get("failures")
    if failures:
        return (f"source report has failures: {list(failures)[:3]} — "
                f"refusing to install calibration")
    if report.get("ok") is not True:
        return (f"source report ok={report.get('ok')!r} is not true — "
                f"refusing to install calibration from a failed report")
    return None


def preflight_mismatch_summary(mismatches: list, engine_expected: dict,
                               engine_actual: dict) -> dict:
    """④预检失配摘要：失配字段直方图（按 kind 计数，最多 3 个样本身份）
    与引擎面（解析到的引擎路径与 sha256）期望/实际对照。"""
    hist: dict = {}
    for mm in mismatches or []:
        mm = mm if isinstance(mm, dict) else {}
        kind = str(mm.get("kind") or mm.get("code") or "unknown")
        slot = hist.setdefault(kind, {"count": 0, "samples": []})
        slot["count"] += 1
        ident = mm.get("identity") or mm.get("key") or ""
        if ident and len(slot["samples"]) < 3:
            slot["samples"].append(str(ident))
    return {"mismatch_field_histogram": hist,
            "engine_face": {"expected": engine_expected,
                            "actual": engine_actual}}
