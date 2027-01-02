#!/usr/bin/env python3
"""SEE-1807 §SPEC-010：账本选测真图回放（脚本交付与 `/tmp` KOL 隔离副本自验）。

判据原命令：
    PYTHONPATH="$PWD/src" python3 tests/integration/check_see1794_select_replay.py --project-root <KOL 隔离副本>

期望语义与可执行口径换算（完整说明同见输出 `conversion_rule` 字段）：
- 在指定隔离副本上核对「账本中每个有覆盖的生产文件 `rel`（`lines[rel]` 非空，含过期），
  改 `rel` 时的 `select_tests(root, [rel])` 选测 `scripts` 覆盖全部上次覆盖它的可执行项」。
- 可执行项换算（与 `select_tests["scripts"]` 同语义，绝不拿带 `::test` 的方法 identity 直接比脚本路径）：
  - GUT 方法记录（`lane="test"`）与脚本车道记录（`lane="script"`）→ 记录 `script` 字段
    （`res://...gd`，缺省时取 `identity` 的 `::` 前段）；
  - Gherkin 记录（`arm="gherkin"` / `identity` 以 `gherkin://` 开头）→ `res://<feature_path>`；
  - 漏选逐项输出时附对应记录 `identity` 仅作诊断定位，比对本身在可执行项集合上做。
- 无账本（无 heads）时按 P15 先调 `ledger_entry.refresh_ledger` 原生闭环建账再回放，输出
  `built_ledger=true` 与建账统计；已建账则 `built_ledger=false` 直接回放。

防假绿与安全守卫：
- `--project-root` 必须 `resolve()` 后位于 `/tmp` 内（拒绝符号链接逃逸到非 `/tmp`）、不含 `.git`
  且含 `project.godot`；违反守卫 → exit `2`（stdout 仍有 JSON 原因）。KOL 只读源与主仓绝不写入。
- 空账本、有覆盖生产文件数为 0、期望可执行项集为空、无执行证据等异常空集 → exit `1` fail-loud，
  绝不报 PASS；任一文件存在漏选可执行项 → exit `1`，并在 `failures` 中逐文件逐项列出
  `missing_items` 与 `missing_identities_by_item`。脚本不派生任何子进程（闭环内部自管引擎腿）。

辅助参数（可选，不带给定参数的判据原命令完整跑「需要时建账 + 全量回放」）：
- `--build-only`：仅建账/确认账本在场并复检全 fresh（未 fresh 返回 `1`），随后供 `--replay-only` 分段使用；
- `--replay-only`：不建账只回放（无 heads → `1`）；
- `--timeout <秒>`：建账腿超时上限（默认 1800）；`--out <path>`：结果 JSON 落盘路径
  （缺省 `<project_root>/.qa-cache/see1807_select_replay_report.json`；stdout 恒输出同一完整 JSON）。
退出码：`0` = PASS（`ok=true`）；`1` = 回放漏选、建账/新鲜度失败或防假绿拒绝；`2` = 用法/路径安全守卫拒绝。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_replay


def _write_and_emit(report: dict, out_path: Path | None, default_out: Path) -> None:
    dest = out_path if out_path is not None else default_out
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="SEE-1807 §SPEC-010 select replay on isolated /tmp KOL copy")
    parser.add_argument("--project-root", required=True, help="KOL isolated copy root (must resolve under /tmp without .git)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build-only", action="store_true", help="only build/check ledger freshness (no replay)")
    mode.add_argument("--replay-only", action="store_true", help="only replay existing ledger (no build)")
    parser.add_argument("--timeout", type=float, default=1800.0, help="build leg timeout seconds (default 1800)")
    parser.add_argument("--out", type=str, default=None, help="report JSON output path")
    args = parser.parse_args(argv)

    default_out = Path("/tmp/see1807_select_replay_report.json")
    try:
        root = ledger_replay.validate_isolated_project_root(args.project_root)
    except ValueError as e:
        default_out = Path("/tmp/see1807_select_replay_report.json")
        report = {"script": "see1794_select_replay", "ok": False, "built_ledger": False,
                  "exit_class": "usage_or_path_guard", "failure_reason": "path_guard_rejected",
                  "error": str(e)}
        _write_and_emit(report, Path(args.out) if args.out else default_out, default_out)
        return 2

    out_arg = Path(args.out).resolve() if args.out else None
    default_out = root / ".qa-cache" / "see1807_select_replay_report.json"
    report, rc = ledger_replay.run_select_replay(
        str(root), build_if_missing=not args.replay_only,
        replay=not args.build_only, timeout_s=args.timeout)
    report["project_root"] = str(root)
    _write_and_emit(report, out_arg, default_out)
    return int(rc)


if __name__ == "__main__":
    raise SystemExit(main())
