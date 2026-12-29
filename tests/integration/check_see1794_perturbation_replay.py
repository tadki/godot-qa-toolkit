#!/usr/bin/env python3
"""SEE-1807 §SPEC-009：13 项真机扰动回放脚本（在 KOL `/tmp` 隔离副本上执行）。

判据原命令（不带辅助参数即完整跑全部 13 项）：
    PYTHONPATH="$PWD/src" python3 tests/integration/check_see1794_perturbation_replay.py --project-root <KOL 隔离副本>

判据与流程（与 issue description《真机回放清单》及回放方法一致）：
1. 前置路径安全守卫：复用 `ledger_replay.validate_isolated_project_root`——`project_root` 经
   `resolve()` 后必须严格位于 `/tmp` 内（拒绝符号链接逃逸到非 `/tmp`）、不含 `.git`、含 `project.godot`。
   违反 → exit `2`（stdout/落盘报告 JSON 说明 `path_guard_rejected`），绝不触碰 KOL 只读源或主仓。
2. 13 项锚点唯一性预检：在施加任何扰动前一次性读取全部锚点文件基线文本，核每项 `old` 在对应
   `anchor_file` 中恰命中 1 次（第 5 项以末行文本作唯一锚点并核文件以 `\n` 结尾且 `probe_new_key`
   原本不存在；第 13 项以源场景 `[node name="LikeHeart"` 为锚点并核目标 `like_heart_v2.tscn` 与
   `.uid` 原本不存在）。任一不唯一/前提不符 → 立即 `ok=false`、`rc=1`（`anchor_uniqueness_failed`），
   一次全量都不跑。锚点明细与每项实际扰动字符串随报告 `anchor_table` 全量披露。
3. 基线账本准备：若账本已存在且 `ledger_entry.freshness_state` 全 fresh 则直接复用（`built_ledger=false`、
   `ledger_action="reused_fresh"`）；无账本或不 fresh 则调 `ledger_entry.refresh_ledger(files=None)`
   走本分支原生闭环建账（`built_ledger=true`），建账后复检非 fresh → `rc=1`。
4. 全量 GUT 执行口径（`runner_mode="cold_single_process_gut_cmdln"`，与 §SPEC-012 全量判据同口径）：
   - 每次跑 `godot --headless --path <project_root> -s res://addons/gut/gut_cmdln.gd -gexit`
     （`subprocess.run` 参数列表直跑、无 shell、无 heredoc），超时由 `--run-timeout` 控制（默认 900s）；
   - 每次运行单独创建位于 `/tmp`、在项目根外部的隔离临时目录作 `HOME`/`XDG_*`/`TMPDIR`/`GODOT_MCP_HOME`
     （并弹出 `GQT_CSV_READ_LOG` 使测试读表日志落各自隔离 `user://`），`finally` 删除整个临时目录，
     不残留也不自嵌套；
   - 结果解析用 gqt 单源 `gutexec.parse`：`Totals` 权威计数（`tests_ran`/`pass_count`/`fail_count`）、
     运行流 `res://` 脚本头 `executed_scripts`、运行流具体失败脚本归属 `failed_scripts`（Run Summary
     通配 `*` 在同名具体归属在场时去重让位；无具体归属的失败名归 `unattributed_tests`）。
     基线有红（`rc!=0`）属正常，判据只看失败脚本集差与覆盖，不以 `rc` 颜色判失败。
5. 每项独立执行：
   - 先恢复基线文件字节与基线 `ledger-v1` 快照（快照在初始账本 fresh 后一次普通复制到私有临时目录）；
   - 跑基线全量 → 施加该项扰动到 `/tmp` 副本文件（仅该项文件）→ 调 `ledger_entry.select_tests(root, [该项文件])`
     选测 → 跑扰动后全量 → `新增变红脚本 = 扰动失败脚本集 − 基线失败脚本集` →
     断言 `选测 scripts 集合 ⊇ 新增变红脚本集合`（脚本数只记录，不作门槛）；
   - `finally` 恢复基线文件与 `ledger-v1` 快照并逐字节核验（`restored_ok`），上一项残留绝不污染下一项。
6. 防假绿与退出码：
   - `rc=0`：仅当锚点全唯一、所跑各项全 `ok=true` 且 `restored_ok=true`，且原命令（不带 `--only`）
     `items_count == 13`。
   - `rc=1`：锚点不唯一、建账失败/不 fresh、全量执行无证据（超时、`Totals` 缺席或 `tests_ran==0`、
     `executed_scripts` 空集——注意 Spec 第 8/12/13 项允许 `new_red` 为空，只要执行证据充分即算通过）、
     选测漏掉任一新增变红脚本（`missing_scripts` 全量列出）、出现新增无脚本归属失败测试
     （`unattributed_new_failed_tests` 非空，防按脚本差集小而假报通过）或恢复失败。
   - `rc=2`：参数错误（argparse）、非 `/tmp`/不安全路径守卫拒绝（`path_guard_rejected`）或 `--only` 序号非法。

报告与辅助参数：stdout 恒为完整 JSON（与 `--out` 一致，默认 `<副本>/.qa-cache/see1807_perturbation_replay_report.json`）；
每项含 `baseline_failed_scripts`、`perturbed_failed_scripts`、`new_red_scripts`、`selected_scripts`、
`covered`/`missing_scripts`/`ok` 与 `baseline_run`/`perturbed_run` 计数摘要。辅助旗标：`--only <逗号序号>`
（子集自验，仍预检全 13 锚点）、`--run-timeout <秒>`（单次全量超时，默认 900）、`--ledger-timeout <秒>`（默认 5400）、`--out <path>`。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_entry
from godot_qa_toolkit.attrmap import ledger_perturb

GODOT_FULL_ARGV_TAIL = ("--headless", "-s", "res://addons/gut/gut_cmdln.gd", "-gexit")


def _godot_bin() -> str:
    return os.environ.get("GQT_GODOT_BIN") or shutil.which("godot") or "godot"


def _isolated_gut_env(iso_root: Path) -> dict:
    env = dict(os.environ)
    env.pop("GQT_CSV_READ_LOG", None)
    sub_map = {
        "HOME": "home", "XDG_DATA_HOME": "xdg-data", "XDG_CONFIG_HOME": "xdg-config",
        "XDG_CACHE_HOME": "xdg-cache", "TMPDIR": "tmp", "TMP": "tmp", "TEMP": "tmp",
        "GODOT_MCP_HOME": "godot-mcp",
    }
    for key, sub in sub_map.items():
        d = iso_root / sub
        d.mkdir(parents=True, exist_ok=True)
        env[key] = str(d)
    return env


def _run_one_full_gut(root: str, timeout_s: int) -> dict:
    iso_dir = Path(tempfile.mkdtemp(prefix="see1807-perturb-gut-iso-"))
    argv = [_godot_bin(), "--headless", "--path", str(root),
            "-s", "res://addons/gut/gut_cmdln.gd", "-gexit"]
    try:
        env = _isolated_gut_env(iso_dir)
        try:
            p = subprocess.run(
                argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors="replace", timeout=int(timeout_s))
            return ledger_perturb.summarize_full_gut_output(int(p.returncode), p.stdout or "")
        except subprocess.TimeoutExpired as e:
            raw = e.stdout or ""
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            return ledger_perturb.summarize_full_gut_output(-1, raw, timed_out=True)
    finally:
        shutil.rmtree(iso_dir, ignore_errors=True)


def _make_run_full(timeout_s: int):
    def _run_full(project_root: str) -> dict:
        return _run_one_full_gut(project_root, timeout_s)

    return _run_full


def _write_report(report: dict, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="SEE-1807 §SPEC-009 perturbation replay on isolated /tmp KOL copy")
    parser.add_argument("--project-root", required=True, help="KOL isolated copy root under /tmp without .git")
    parser.add_argument("--only", type=str, default=None, help="optional comma-separated subset indices (default all 13)")
    parser.add_argument("--run-timeout", type=int, default=900, help="per full GUT run timeout seconds (default 900)")
    parser.add_argument("--ledger-timeout", type=int, default=5400, help="closed-loop ledger build timeout (default 5400)")
    parser.add_argument("--out", type=str, default=None, help="report JSON path (default inside <copy>/.qa-cache)")
    args = parser.parse_args(argv)

    if args.run_timeout < 1 or args.ledger_timeout < 1:
        report = {"script_name": "see1794_perturbation_replay", "ok": False,
                  "failure_reason": "timeouts_must_be_positive"}
        _write_report(report, Path(args.out) if args.out else Path("/tmp/see1807_perturbation_replay_report.json"))
        return 2
    try:
        root = ledger_perturb.validate_project_root(args.project_root)
    except ValueError as e:
        report = {"script_name": "see1794_perturbation_replay", "ok": False,
                  "failure_reason": "path_guard_rejected", "error": str(e)}
        _write_report(report, Path(args.out) if args.out else Path("/tmp/see1807_perturbation_replay_report.json"))
        return 2

    default_out = root / ".qa-cache" / "see1807_perturbation_replay_report.json"
    out_path = Path(args.out).resolve() if args.out else default_out
    report, rc = ledger_perturb.run_perturbation_replay(
        str(root), run_full_fn=_make_run_full(args.run_timeout),
        select_fn=lambda r, files: ledger_entry.select_tests(r, files),
        only=args.only, ledger_timeout_s=args.ledger_timeout)
    report["anchor_table"] = [
        {k: s[k] for k in ("index", "mode", "file", "anchor_file", "old", "new", "title")}
        for s in ledger_perturb.PERTURBATIONS
    ]
    report["judgement_semantics"] = (
        "per item: restore baseline files & ledger-v1 snapshot -> baseline full GUT "
        "(godot --headless --path <root> -s res://addons/gut/gut_cmdln.gd -gexit) -> apply perturbation -> "
        "select_tests(root, [changed_file]) -> perturbed full GUT (same command) -> "
        "new_red_scripts = perturbed_failed_scripts - baseline_failed_scripts -> assert selected_scripts "
        "superset of new_red_scripts; counts recorded only, never thresholded; full run without execution "
        "evidence (timeout, missing Totals, tests_ran==0 or empty executed_scripts) fails rc=1"
    )
    _write_report(report, out_path)
    return int(rc)


if __name__ == "__main__":
    raise SystemExit(main())
