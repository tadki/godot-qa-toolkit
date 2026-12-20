"""SEE-1772 §SPEC-001：gherkin 域 handler（compile/precheck/命令入口）。

从 cli.py 抽出。调用共享契约面经 ``cli_support.X`` 晚绑定。"""

from __future__ import annotations

import argparse

import json

from pathlib import Path

from . import cli_support


def _gherkin_compile(args: argparse.Namespace) -> int:
    from pathlib import Path as _P

    from .gherkin.addon import AddonError, compile_preflight, resolve_feature
    from .gherkin.compile import compile_feature
    from .gherkin.suite import (SuiteError, compile_keys_auto_suite,
                               compile_keys_to_suite)

    keys = getattr(args, "keys", None)
    out_dir = getattr(args, "out_dir", None)
    if args.feature and keys is not None:
        # SEE-1769 §SPEC-005：两个互斥选择器同时给出 → 任何写入前具名失败，
        # 不静默丢弃显式参数（与「needs <feature> or --keys」同形）。
        error = ("gherkin compile accepts either <feature> or --keys, "
                 "not both — pass exactly one selector")
        return cli_support._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": error},
            "failures": [{"reason": error}],
        })
    if not args.feature and keys:
        # §SPEC-035 keys 模式：目录即选择集。§SPEC-016 / C1-R2 纪律：
        # 自动创建的私有目录在任一失败路径回收（零残留）；显式 out-dir
        # 由调用方持有——校验（schema 握手 + key 解析）先于任何写入，
        # 不建也不删调用方目录。AddonError 收口进统一 JSON 契约。
        key_list = [k.strip() for k in keys.split(",") if k.strip()]
        try:
            if out_dir:
                compile_preflight(args.project_root)
                for k in key_list:
                    resolve_feature(args.project_root, k)
                rec = compile_keys_to_suite(args.project_root, key_list,
                                            _P(out_dir).resolve())
            else:
                rec = compile_keys_auto_suite(args.project_root, key_list)
        except SuiteError as e:
            return cli_support._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "suite_error": True},
                "failures": [{"reason": f"suite_error: {e}"}],
            })
        except AddonError as e:
            return cli_support._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "addon_error": True},
                "failures": [{"reason": f"addon_error: {e}"}],
            })
        return cli_support._emit({
            "tool": "gherkin", "ok": True,
            "summary": {
                "mode": "private-suite",
                "keys": rec["keys"],
                "suite_dir": rec["suite_dir"],
                "wrote": [f"generated/test_{k}.gd" for k in rec["keys"]],
            },
            "failures": [],
        })
    if not args.feature:
        return cli_support._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": "gherkin compile needs <feature> or --keys"},
            "failures": [{"reason": "gherkin compile needs <feature> or "
                                    "--keys"}],
        })
    clean_report: dict = {}
    suite, error = compile_feature(
        args.feature, args.project_root,
        write=args.write, clean=not args.no_clean, out_dir=out_dir,
        clean_report=clean_report)
    if error is not None:
        return cli_support._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": error["reason"]},
            "failures": [error],
        })
    wrote = []
    summary = {
        "feature": suite.ir["feature"],
        "feature_key": suite.feature_key,
        "cases": len(suite.ir["cases"]),
        "ir_hash": suite.manifest["ir_hash"],
    }
    if args.write:
        if out_dir:
            base = _P(out_dir).resolve().relative_to(
                _P(args.project_root).resolve()).as_posix()
            wrote = [
                f"{base}/ir/{suite.feature_key}.json",
                f"{base}/generated/test_{suite.feature_key}.gd",
                f"{base}/generated/gherkin_worker.gd",
                f"{base}/generated/{suite.feature_key}.manifest.json",
            ]
        else:
            wrote = [
                f"gherkin/ir/{suite.feature_key}.json",
                f"gherkin/generated/test_{suite.feature_key}.gd",
                "gherkin/generated/gherkin_worker.gd",
                f"gherkin/generated/{suite.feature_key}.manifest.json",
            ]
            # SEE-1665 §SPEC-001：clean 披露——被清理/被保留的对象具名
            # 可查（待运行自有套件保留不静默，A-041）。
            summary["clean"] = {
                "removed": clean_report.get("removed", []),
                "kept_unowned": clean_report.get("kept_unowned", []),
                "kept_owned_suites": clean_report.get(
                    "kept_owned_suites", []),
            }
    summary["wrote"] = wrote
    return cli_support._emit({
        "tool": "gherkin", "ok": True,
        "summary": summary,
        "failures": [],
    })

def _gherkin_domain_precheck(args: argparse.Namespace) -> int | None:
    """§SPEC-016（Final Review #6）：域检查（重放/键解析/schema）先于二进制
    配置校验——篡改产物 + 非法 --godot-bin 时必须先报域错误，不得被环境
    错误抢占。纯本地检查，零 Godot 进程。返回 int 表示已完成的错误响应。"""
    from pathlib import Path as _P

    from .gherkin.addon import AddonError, compile_preflight, resolve_feature
    from .gherkin.run import GherkinRunError, replay_check
    from .gherkin.suite import SuiteError, ensure_suite_dir_in_project
    root = getattr(args, "directory", None) or args.project_root
    root_p = _P(root)
    if getattr(args, "suite_dir", None):
        # §SPEC-019 DEF-2：containment 必须先于一切读取（含重放）——项目外
        # suite-dir 具名失败，不 glob、不 replay。
        try:
            ensure_suite_dir_in_project(root_p, args.suite_dir)
        except SuiteError as e:
            return cli_support._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "suite_error": True},
                "failures": [{"reason": f"suite_error: {e}"}],
            })
    schema_exists = (root_p / "addons" / "gqt_gherkin" /
                      "schema.json").is_file()
    manifests = []
    if getattr(args, "suite_dir", None):
        manifests = sorted((_P(args.suite_dir) / "generated").glob(
            "*.manifest.json"))
    elif getattr(args, "key", None):
        manifests = [root_p / "gherkin" / "generated" /
                     f"{args.key}.manifest.json"]
        manifests = [m for m in manifests if m.is_file()]
    if not schema_exists and not manifests:
        # 无产物可比对域状态——不抢占既有二进制配置错误契约（§SPEC-1525）。
        return None
    try:
        if args.gherkin_command == "mutate":
            replay_check(root, args.key)
        elif getattr(args, "suite_dir", None):
            gen = _P(args.suite_dir) / "generated"
            for man in sorted(gen.glob("*.manifest.json")):
                replay_check(root, man.name.removesuffix(".manifest.json"),
                            suite_dir=args.suite_dir)
        elif getattr(args, "gherkin_probe_keys", None):
            keys = [k.strip() for k in str(args.gherkin_probe_keys).split(",")
                    if k.strip()]
            compile_preflight(root)
            for k in keys:
                resolve_feature(root, k)
        elif getattr(args, "key", None):
            replay_check(root, args.key)
    except (GherkinRunError, SuiteError, AddonError) as e:
        return cli_support._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": str(e), "run_error": True},
            "failures": [{"reason": f"run_error: {e}"}],
        })
    return None

def cmd_gherkin(args: argparse.Namespace) -> int:
    from .gherkin.run import GherkinRunError, run_suite
    from .gherkin.suite import SuiteError, run_gherkin_probe, run_suite_dir

    if args.gherkin_command == "compile":
        return _gherkin_compile(args)
    # run / mutate：域检查先行（§SPEC-016），再解析二进制配置。
    domain = _gherkin_domain_precheck(args)
    if domain is not None:
        return domain
    early = cli_support._apply_godot_bin_or_contract("gherkin", args)
    if early is not None:
        return early
    # A-BUG-06（SEE-1668 §SPEC-001）：run / mutate 接上既有导入引导
    # （与 mutation / coverage / measure run 同一处实现）——全新克隆缺
    # `.godot` 时先自动导入一次，失败 fail-loud；compile 不引入引擎
    # 调用，故只接这两叶。逃生门（GQT_AUTO_IMPORT=0）语义不变。
    # CR-2（SEE-1668）：`directory` 位置参数是「alternative project
    # root」，引擎在它里面跑——引导与门必须作用同一根，不能恒用
    # `--project-root`（该形态下全新克隆此前拿不到导入引导）。
    # CR-10（SEE-1668）：compile 已在入口早退，此处 gherkin_command 恒为
    # run / mutate，恒真条件删除。
    root_for_gate = (getattr(args, "directory", None) or args.project_root)
    rc = cli_support._bootstrap_import_or_contract("gherkin", args, root=root_for_gate)
    if rc is not None:
        return rc
    rc = cli_support._gherkin_import_cache_gate(args, root=root_for_gate)
    if rc is not None:
        return rc
    # §SPEC-079 B：启动校验不在入口静态拦截（无 godot CI 形态的 mocked
    # 用例不得在 mock 生效前被打回），真实拉起点的 spawn_godot 统一把
    # 内核级启动失败转 BinaryConfigError，由下方领域 JSON 出口收口。
    from .gutexec.engine import BinaryConfigError
    probe_keys = getattr(args, "gherkin_probe_keys", None)
    suite_dir_arg = getattr(args, "suite_dir", None)
    if args.gherkin_command == "run" and (probe_keys or suite_dir_arg):
        if probe_keys and suite_dir_arg:
            return cli_support._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": "--gherkin-probe-keys compiles its "
                                     "own private suite dir; --suite-dir "
                                     "is mutually exclusive"},
                "failures": [{"reason": "mutually exclusive flags"}],
            })
        try:
            if probe_keys:
                keys = [k.strip() for k in probe_keys.split(",")
                        if k.strip()]
                if not keys:
                    return cli_support._emit({
                        "tool": "gherkin", "ok": False,
                        "summary": {"error": "no keys parsed"},
                        "failures": [{"reason": "no keys parsed"}],
                    })
                probe = run_gherkin_probe(args.project_root, keys,
                                          timeout_s=args.timeout)
                # §SPEC-009/010（QA DEF-3 第四轮）：诊断键与默认 `--key`
                # 形态同位——输出顶层，summary 里不重复。
                from .gherkin.run import _with_gut_diagnostics
                summary = {k: v for k, v in probe.items()
                           if k != "gut_diagnostics"}
                return cli_support._emit(_with_gut_diagnostics(
                    {"tool": "gherkin", "ok": probe["suite_ok"],
                     "summary": summary, "failures": []},
                    probe.get("gut_diagnostics")))
            record = run_suite_dir(args.project_root, suite_dir_arg,
                                   timeout_s=args.timeout)
            from .gherkin.run import _with_gut_diagnostics
            summary = {k: v for k, v in record.items()
                       if k != "gut_diagnostics"}
            return cli_support._emit(_with_gut_diagnostics(
                {"tool": "gherkin", "ok": record["ok"],
                 "summary": summary, "failures": []},
                record.get("gut_diagnostics")))
        except BinaryConfigError as e:
            return cli_support._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e)},
                "failures": [{"reason": str(e)}],
            })
        except GherkinRunError as e:
            return cli_support._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "run_error": True},
                "failures": [{"reason": f"run_error: {e}"}],
            })
        except SuiteError as e:
            return cli_support._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "suite_error": True},
                "failures": [{"reason": f"suite_error: {e}"}],
            })
    if not args.key:
        return cli_support._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": "--key is required without "
                                 "--suite-dir/--gherkin-probe-keys"},
            "failures": [{"reason": "--key is required"}],
        })
    try:
        if args.gherkin_command == "mutate":
            from .gherkin.mutate_runner import run_mutate
            return cli_support._emit(run_mutate(
                args.directory if args.directory else args.project_root,
                args.key, timeout_s=args.timeout, use_worker=args.worker))
        return cli_support._emit(run_suite(args.directory if args.directory
                               else args.project_root, args.key,
                               timeout_s=args.timeout))
    except BinaryConfigError as e:
        return cli_support._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": str(e)},
            "failures": [{"reason": str(e)}],
        })
    except GherkinRunError as e:
        return cli_support._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": str(e), "run_error": True},
            "failures": [{"reason": f"run_error: {e}"}],
        })
