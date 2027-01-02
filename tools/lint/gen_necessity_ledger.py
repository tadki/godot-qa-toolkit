#!/usr/bin/env python3
"""生成 §SPEC-054 读仓测试「必要且等价」台账（逐条判定，禁止类级模板）。

用法：
  python3 tools/lint/gen_necessity_ledger.py --out <台账路径> [--project-root <仓根>]
核验（Spec §SPEC-054 机器命令）：
  PYTHONPATH="$PWD/src" python3 tools/lint/scan_input_decl_audit.py --ledger <台账路径>

逐条判定数据在 ``tools/lint/see1825_necessity_entries.py``（ENTRIES），
键必须与机器审计 checked 集合一一对应（缺失/多余即生成失败）。
"""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_HERE = Path(__file__).resolve().parent


def build_markdown(root: Path) -> str:
    local_entries = _HERE / "see1825_necessity_entries.py"
    entries_mod = _load("see1825_necessity_entries_gen",
                        local_entries if local_entries.is_file()
                        else root / "tools/lint/see1825_necessity_entries.py")
    aud = _load("scan_input_decl_audit_gen",
                _HERE / "scan_input_decl_audit.py")
    audit = aud.audit_declarations(root)
    checked = {e["target"]: e for e in audit["checked"]}
    data = entries_mod.ENTRIES

    missing = sorted(set(checked) - set(data))
    extra = sorted(set(data) - set(checked))
    if missing or extra:
        raise SystemExit(
            f"per-entry data not 1:1 with machine set: missing={missing[:6]} "
            f"extra={extra[:6]}")

    by_decl = {}
    for t, e in checked.items():
        by_decl[t] = e

    kept = sum(1 for e in data.values() if e["disposal"].startswith("保留"))
    adapted = sum(1 for e in data.values()
                  if e["disposal"].startswith("等价改造"))
    retired = sum(1 for e in data.values() if e["disposal"].startswith("退役"))

    lines = [
        "# D-015 读仓测试「必要且等价」台账（§SPEC-054 逐条判定）",
        "",
        "逐条判定数据在 `tools/lint/see1825_necessity_entries.py`（ENTRIES），"
        "由本生成器与机器审计 checked 集合强制 1:1 后渲染；"
        "核验命令：`PYTHONPATH=\"$PWD/src\" python3 tools/lint/scan_input_decl_audit.py "
        "--ledger <本文件>`。",
        "",
        f"- 机器读仓测试目标数：`{len(checked)}`；台账行数：`{len(data)}`（1:1）。",
        f"- 处置统计：保留 `{kept}` / 等价改造（本批已完成）`{adapted}` / 退役 `{retired}`。",
        "- 本批已完成等价改造：`test_see1726_version`（退役全仓陈旧扫描+runbook 计数钉、"
        "声明收窄 root_all）、`test_default_parallel_see1413`（退役 README 字面钉）、"
        "`test_see1813_normalize_linear`（语料数字钉改内容指纹）、"
        "`test_risk_hardener_see1546`/`test_prb_hardener_see1546`（grep 子进程→仓内扫描）、"
        "`test_see1825_tree_sentinel_guard`（补 tools_all 声明修复过窄）。",
        "",
        "| 目标标签 | 读哪些文件 | 想防什么 | 必要性 | 非扫库等价写法评估 | 处置 | 声明核对 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for label in sorted(data):
        e = data[label]
        machine = by_decl[label]
        decl = (f"{e['decl']}；机器声明类别 {machine['declared_cats'] or '（keep/显式 data 路线）'}")
        lines.append("| `" + label + "` | " + " | ".join(
            cell.replace("|", "/") for cell in
            (e["reads"], e["purpose"], e["necessity"], e["equivalence"],
             e["disposal"], decl)) + " |")

    lines += [
        "",
        "## 附注",
        "",
        "- 低优先级改造候选（保留处置不变，列 B06e/后续）：兄弟测试模块夹具下沉 tests/support 6 项、"
        "声明收窄（4 个 real c3r2x 的 tests_all、3 处 join 伪根 root_all）、"
        "`test_low_fixes_see1405` 残留钉迁入 semantic_retirement、"
        "`test_see1720_wait_caps_sites` 长期方案 = `wait_timeout_s` 必参化（API 变更需立项）。",
        "- 机器审计盲区（随改造批修复）：存在性读不可见（已以 tools_all 声明补 tree_sentinel_guard）；"
        "join 伪根类；declared ⊃ required 无告警——建议后续在 `--ledger` 同层加过声明检查。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--project-root", default=None)
    args = ap.parse_args(argv)
    root = Path(args.project_root or Path(__file__).resolve().parents[2]).resolve()
    Path(args.out).write_text(build_markdown(root), encoding="utf-8")
    print(f"generated {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
