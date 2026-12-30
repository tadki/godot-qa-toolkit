#!/usr/bin/env python3
"""生成 §SPEC-054「必要且等价」台账 Markdown（与机器审计识别的读仓测试一一对应）。

用法：
  python3 tools/lint/gen_necessity_ledger.py --out <台账路径> [--project-root <仓根>]
核验（Spec §SPEC-054 机器命令）：
  PYTHONPATH="$PWD/src" python3 tools/lint/scan_input_decl_audit.py --ledger <台账路径>
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
from pathlib import Path


def _load_audit(root: Path):
    local = Path(__file__).with_name("scan_input_decl_audit.py")
    p = local if local.is_file() else (root / "tools/lint/scan_input_decl_audit.py")
    spec = importlib.util.spec_from_file_location("scan_input_decl_audit_gen", str(p))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _purpose(text: str, label: str) -> str:
    root_purpose = {
        "//:requirements_test": "锁文件与 requirements.in 版本、哈希一致门（防离线依赖漂移）",
        "//:ruff_f821_test": "全 src/tests Python 未定义名静态门（防 NameError 合入）",
        "//:import_gate_test": "包编译与叶子入口 --help 冒烟门（防 import 即炸）",
        "//:complexity_gate_test": "圈复杂度门（防超标复杂度函数混入）",
        "//:kol_targets_manifest_test": "KOL 目标名单与宏表一致门（防名单漂移）",
        "//:gazelle_test": "全工作区 BUILD 生成新鲜度门（防手改/漏生成 BUILD）",
        "//:scan_inputs_declared_test": "本门自身：核对所有读仓测试类别声明或 external 二选一",
    }
    if label in root_purpose:
        return root_purpose[label]
    try:
        doc = ast.get_docstring(ast.parse(text)) or ""
        line = next((ln.strip() for ln in doc.splitlines() if ln.strip()), "")
    except SyntaxError:
        line = ""
    line = (line or label).replace("|", "/").replace("`", "").strip()
    return line[:90]


def _classify(e: dict, text: str) -> tuple[str, str, str, str]:
    label, rel = e["target"], e["file"]
    purpose = _purpose(text, label)
    cats = e["declared_cats"] or [s.replace("//:cat_", "").removesuffix("_info") for s in e["build_cat_labels"]]
    cat_str = ", ".join(sorted(set(cats))) if cats else "规则自身显式 data / external"
    name = Path(rel).name

    if label == "//:scan_inputs_declared_test":
        return (purpose, "必要（保留：根级自证门，防后续手抄表/漏声明回潮）",
                "审计的是构建图声明关系而非运行行为，纯 AST 静态检查即等价且已零子进程 → 保留静态审计",
                f"自身规则 data 声明 {cat_str}，使审计在沙箱 runfiles 内能看到完整测试与 BUILD 集合")

    if e["real_godot"]:
        return (purpose, "必要（保留：真机车道用例，非源码扫描门；本批不删真机语义）",
                "测试对象是引擎运行时行为而非源码文本扫描；无「不读夹具模板」等价写法 → 保留并补类别输入",
                f"声明 {cat_str}（原手抄 EXTRA_DATA 迁移为 tests 目录类别，自动包含同目录新增文件）")

    if "atomization_lint" in name or any(k in name for k in (
            "lint_rules", "scc", "digest_parity", "derived_cache", "low_fixes",
            "cli_semantic", "semantic_retirement", "g_common_entry", "prb_hardener",
            "risk_hardener", "runplan_policy", "mechanism_audit", "structure_pin", "renew_pin",
            "governance", "facade_removed", "shape_scan", "cli_split_pins", "cap_consumers",
            "wait_caps", "crap_parity", "1720")) or e["required_cats"]:
        necessity = "必要（保留：运行期读仓做结构/扫描/回归检查）"
        equivalence = ("防的是未登记的新违规文件、新导入边或未在 deps 显式列出的新模块，"
                       "只 import 已知模块无法等价发现它们 → 本批不改为单模块，保留目录扫描并收窄到所需类别")
    else:
        necessity = "必要（保留：断言输入为仓内夹具/录制/脚本文件）"
        equivalence = ("测试对象就是该夹具/录制/被加载脚本的内容与路径行为，不存在脱离该文件的等价输入 → "
                       "保留文件读取并把原来手抄 data 迁移为目录类别声明")

    if any(k in name for k in ("default_parallel", "ci_workflow", "bump_disclosure",
                                "entry_granularity", "version", "final_review_r25")):
        equivalence += "；其中文档字面/固定词组钉属 Leader 排期的下一批（D-015/016）钉治理候选，本批不借道改语义"
    scope = f"声明目录类别：{cat_str}（与 required_cats 机器核对一致，新增同类文件自动进类别包）"
    return (purpose, necessity, equivalence, scope)


def build_markdown(root: Path) -> str:
    aud = _load_audit(root)
    audit = aud.audit_declarations(root)
    entries = sorted(audit["checked"], key=lambda e: e["target"])
    lines = [
        "# D-014 读仓测试「必要且等价」台账（§SPEC-054，与机器审计一一对应）",
        "",
        f"- 生成方式：`python3 tools/lint/gen_necessity_ledger.py --out <本文件>`（行集完全由 `scan_input_decl_audit.audit_declarations` 的 `checked` 机器集合生成，零手抄标签）。",
        f"- 台账行数：`{len(entries)}`（机器计算值）；核验命令：`PYTHONPATH=\"$PWD/src\" python3 tools/lint/scan_input_decl_audit.py --ledger <本文件>`。",
        f"- 本批做非扫库等价改造（改 `inspect.getsource` 走模块 `deps` 追踪、移出目录读仓集合）的测试：`//tests/unit:test_c2r3_gherkin_verdict_see1631`、`//tests/unit:test_c3r14_qa_defects`（详见附注，不重复计入下表目录读仓集合）。",
        "",
        "| 目标标签 | 想防什么 | 必要性结论 | 非扫库等价写法与处置 | 声明范围与理由 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for e in entries:
        p = root / e["file"]
        txt = p.read_text(encoding="utf-8") if p.is_file() and e["file"].endswith(".py") else ""
        cells = (e["target"],) + _classify(e, txt)
        clean = [c.replace("|", "/").replace("\n", " ") for c in cells]
        lines.append("| `" + "` | `".join(clean) + "` |")
    lines += [
        "",
        "## 附注（非表格行，不进一一对应集合）",
        "",
        "- `//tests/unit:test_c2r3_gherkin_verdict_see1631`：单模块重复函数检查改为 `inspect.getsource(increment)`，模块文件由既有 `deps` `srcs` 精确追踪，零目录类别输入。",
        "- `//tests/unit:test_c3r14_qa_defects`：`.renew-tmp` 拼串检查改为 `inspect.getsource(verdict_source)`，同理零目录类别输入。",
        "- 纯合成 AST 测试（如 `test_atomization_lint_forms_see1772`、`test_atomization_lint_rev15_see1658`、`test_see1667_scan_*`）运行期只读 `tmp_path` 临时目录，已核实无目录类别 `deps`，不挂多余仓库输入。",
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
