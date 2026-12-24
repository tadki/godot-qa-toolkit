"""SEE-1772 §SPEC-001：gherkin 域 handler（compile/precheck/命令入口）。

从 cli.py 抽出。调用共享契约面经 ``cli_preflight.X`` 晚绑定。"""

from __future__ import annotations

import argparse



from . import cli_envelope, cli_preflight


def _gherkin_compile(args: argparse.Namespace) -> int:
    from pathlib import Path as _P

    from .gherkin.addon import AddonError
    from .gherkin.compile import compile_feature
    from .gherkin.run import gherkin_error_envelope
    from .gherkin.suite import (SuiteError, compile_keys_auto_suite,
                               compile_keys_to_suite,
                               preflight_and_resolve_keys)

    keys = getattr(args, "keys", None)
    out_dir = getattr(args, "out_dir", None)
    if args.feature and keys is not None:
        # SEE-1769 §SPEC-005：两个互斥选择器同时给出 → 任何写入前具名失败，
        # 不静默丢弃显式参数（与「needs <feature> or --keys」同形）。
        error = ("gherkin compile accepts either <feature> or --keys, "
                 "not both — pass exactly one selector")
        return cli_envelope.emit_error('gherkin', error)
    if not args.feature and keys:
        # §SPEC-035 keys 模式：目录即选择集。§SPEC-016 / C1-R2 纪律：
        # 自动创建的私有目录在任一失败路径回收（零残留）；显式 out-dir
        # 由调用方持有——校验（schema 握手 + key 解析）先于任何写入，
        # 不建也不删调用方目录。AddonError 收口进统一 JSON 契约。
        key_list = [k.strip() for k in keys.split(",") if k.strip()]
        try:
            if out_dir:
                preflight_and_resolve_keys(args.project_root, key_list)
                rec = compile_keys_to_suite(args.project_root, key_list,
                                            _P(out_dir).resolve())
            else:
                rec = compile_keys_auto_suite(args.project_root, key_list)
        except SuiteError as e:
            return cli_envelope._emit(gherkin_error_envelope(
                str(e), "suite_error"))
        except AddonError as e:
            return cli_envelope._emit(gherkin_error_envelope(
                str(e), "addon_error"))
        return cli_envelope._emit({
            "tool": "gherkin", "ok": True,
            "summary": {
                "mode": "private-suite",
                "keys": rec["keys"],
                "suite_dir": rec["suite_dir"],
                # SEE-1772 §SPEC-007 I10：wrote 披露单源 suite
                # .compile_keys_to_suite（suite-dir 相对实际写入路径）。
                "wrote": rec["wrote"],
            },
            "failures": [],
        })
    if not args.feature:
        return cli_envelope.emit_error('gherkin', 'gherkin compile needs <feature> or --keys')
    clean_report: dict = {}
    suite, error = compile_feature(
        args.feature, args.project_root,
        write=args.write, clean=not args.no_clean, out_dir=out_dir,
        clean_report=clean_report)
    if error is not None:
        return cli_envelope._emit({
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
        # SEE-1772 §SPEC-007 I10：实际写入路径随 compile_feature 返回值
        # 披露（suite.wrote，项目根相对逐文件）——入口不再手写布局。
        # getattr 缺省 []：compile 的测试替身（最小 ir/manifest 形状）
        # 不携带该字段。
        wrote = list(getattr(suite, "wrote", []))
        if not out_dir:
            # SEE-1665 §SPEC-001：clean 披露——被清理/被保留的对象具名
            # 可查（待运行自有套件保留不静默，A-041）。
            summary["clean"] = {
                "removed": clean_report.get("removed", []),
                "kept_unowned": clean_report.get("kept_unowned", []),
                "kept_owned_suites": clean_report.get(
                    "kept_owned_suites", []),
            }
    summary["wrote"] = wrote
    return cli_envelope._emit({
        "tool": "gherkin", "ok": True,
        "summary": summary,
        "failures": [],
    })

def _gherkin_domain_precheck(args: argparse.Namespace) -> int | None:
    """§SPEC-016（Final Review #6）：域检查（重放/键解析/schema）先于二进制
    配置校验——篡改产物 + 非法 --godot-bin 时必须先报域错误，不得被环境
    错误抢占。纯本地检查，零 Godot 进程。返回 int 表示已完成的错误响应。"""
    from pathlib import Path as _P

    from .gherkin.addon import AddonError
    from .gherkin.run import GherkinRunError, gherkin_error_envelope, replay_check
    from .gherkin.suite import SuiteError, ensure_suite_dir_in_project
    root = getattr(args, "directory", None) or args.project_root
    root_p = _P(root)
    if getattr(args, "suite_dir", None):
        # §SPEC-019 DEF-2：containment 必须先于一切读取（含重放）——项目外
        # suite-dir 具名失败，不 glob、不 replay。
        try:
            ensure_suite_dir_in_project(root_p, args.suite_dir)
        except SuiteError as e:
            return cli_envelope._emit(gherkin_error_envelope(
                str(e), "suite_error"))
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
            from .gherkin.addon import compile_preflight, resolve_feature
            compile_preflight(root)
            for k in keys:
                resolve_feature(root, k)
        elif getattr(args, "key", None):
            replay_check(root, args.key)
    except (GherkinRunError, SuiteError, AddonError) as e:
        return cli_envelope._emit(gherkin_error_envelope(
            str(e), "run_error"))
    return None

def _gherkin_perf_block(record: dict, block: "dict | None") -> None:
    """SEE-1802 2B 返修（中 1，§SPEC-011 只加 summary.perf）：信封形态
    （tool/ok/summary/failures，如 `run_suite` 返回值与 `run_mutate`
    信封）→ `summary.perf`；结果 record 形态（如 probe/suite_dir
    record）→ 顶层 `perf`（经 gherkin_result_envelope 流入 summary）。"""
    if block is None:
        return
    if isinstance(record.get("summary"), dict) and "failures" in record:
        record["summary"].setdefault("perf", block)
    else:
        record["perf"] = block


def _gherkin_perf_hold(args: argparse.Namespace, gcmd: str):
    """gherkin run/mutate 引擎包络（SEE-1802 2B，§2.5）：1 份引擎包络
    `perf.hold`；CLI 入口门已登记同入口计划时复用（一次命令恰一份
    租约）。预算失败（decision=fail）在 hold 进入时抛具名错误，由
    cmd_gherkin 的预算 except 转具名信封。"""
    from .gutexec import perf as _perf
    root = (getattr(args, "directory", None) or args.project_root)
    return _perf.hold(_perf.resolve_entry_plan(
        f"gherkin_{gcmd}",
        {"entry": f"gherkin_{gcmd}", "units": {"engine": 1},
         "requested_jobs": 1,
         "timeout_s": int(getattr(args, "timeout", 0) or 120),
         "project_root": root}))


def cmd_gherkin(args: argparse.Namespace) -> int:
    from .gherkin.run import GherkinRunError, gherkin_error_envelope, run_suite
    from .gherkin.suite import (SuiteError, parse_probe_keys,
                                run_gherkin_probe, run_suite_dir)
    from .gutexec import perf

    if args.gherkin_command == "compile":
        return _gherkin_compile(args)
    # run / mutate：域检查先行（§SPEC-016），再解析二进制配置。
    domain = _gherkin_domain_precheck(args)
    if domain is not None:
        return domain
    early = cli_preflight._apply_godot_bin_or_contract("gherkin", args)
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
    rc = cli_preflight._bootstrap_import_or_contract("gherkin", args, root=root_for_gate)
    if rc is not None:
        return rc
    rc = _gherkin_import_cache_gate(args, root=root_for_gate)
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
            return cli_envelope._emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": "--gherkin-probe-keys compiles its "
                                     "own private suite dir; --suite-dir "
                                     "is mutually exclusive"},
                "failures": [{"reason": "mutually exclusive flags"}],
            })
        try:
            if probe_keys:
                # SEE-1772 §SPEC-007 I10：keys 预检单源 suite
                # .parse_probe_keys；空选择集维持原 emit_error 出口
                # （stdout 字节不变）。
                try:
                    keys = parse_probe_keys(probe_keys)
                except SuiteError as _pk_err:
                    return cli_envelope.emit_error('gherkin', str(_pk_err))
                with _gherkin_perf_hold(args, "run") as _perf_h:
                    probe = run_gherkin_probe(args.project_root, keys,
                                              timeout_s=args.timeout)
                if probe.get("skipped_reason"):
                    # SEE-1802 2B 返修（中 1/D-002）：预算让路未跑成 →
                    # 具名信封（不与测试失败同形，reason 为让路短码）。
                    return cli_envelope._emit({
                        "tool": "gherkin", "ok": False,
                        "summary": {"error": probe.get("error")
                                    or probe["skipped_reason"]},
                        "failures": [{"reason": probe["skipped_reason"]}]})
                _gherkin_perf_block(probe, _perf_h.disclosure())
                # SEE-1772 §SPEC-007 I10：信封组装收口 gherkin 公开单源。
                from .gherkin.run import gherkin_result_envelope
                return cli_envelope._emit(gherkin_result_envelope(
                    probe, ok_field='suite_ok'))
            with _gherkin_perf_hold(args, "run") as _perf_h:
                record = run_suite_dir(args.project_root, suite_dir_arg,
                                       timeout_s=args.timeout)
            _gherkin_perf_block(record, _perf_h.disclosure())
            from .gherkin.run import gherkin_result_envelope
            return cli_envelope._emit(gherkin_result_envelope(record))
        except (perf.BudgetWaitTimeoutError,
                perf.BudgetUnavailableError) as e:
            # SEE-1802 2B：预算异常 except 放最前——具名信封 exit 1、
            # stdout 单 JSON、failures[0].reason 短码。
            code = ("budget_wait_timeout"
                    if isinstance(e, perf.BudgetWaitTimeoutError)
                    else "budget_unavailable")
            return cli_envelope._emit({"tool": "gherkin", "ok": False,
                                       "summary": {"error": str(e)},
                                       "failures": [{"reason": code}]})
        except BinaryConfigError as e:
            return cli_envelope.emit_error('gherkin', str(e))
        except GherkinRunError as e:
            return cli_envelope._emit(gherkin_error_envelope(
                str(e), "run_error"))
        except SuiteError as e:
            return cli_envelope._emit(gherkin_error_envelope(
                str(e), "suite_error"))
    if not args.key:
        return cli_envelope._emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": "--key is required without "
                                 "--suite-dir/--gherkin-probe-keys"},
            "failures": [{"reason": "--key is required"}],
        })
    try:
        if args.gherkin_command == "mutate":
            from .gherkin.mutate_runner import run_mutate
            with _gherkin_perf_hold(args, "mutate") as _perf_h:
                envelope = run_mutate(
                    args.directory if args.directory else args.project_root,
                    args.key, timeout_s=args.timeout, use_worker=args.worker)
            block = _perf_h.disclosure()
            (envelope.get("summary") or {}).setdefault("perf", block)
            return cli_envelope._emit(envelope)
        with _gherkin_perf_hold(args, "run") as _perf_h:
            record = run_suite(args.directory if args.directory
                               else args.project_root, args.key,
                               timeout_s=args.timeout)
        _gherkin_perf_block(record, _perf_h.disclosure())
        return cli_envelope._emit(record)
    except (perf.BudgetWaitTimeoutError,
            perf.BudgetUnavailableError) as e:
        # SEE-1802 2B：预算异常 except 放最前——具名信封 exit 1、
        # stdout 单 JSON、failures[0].reason 短码。
        code = ("budget_wait_timeout"
                if isinstance(e, perf.BudgetWaitTimeoutError)
                else "budget_unavailable")
        return cli_envelope._emit({"tool": "gherkin", "ok": False,
                                   "summary": {"error": str(e)},
                                   "failures": [{"reason": code}]})
    except BinaryConfigError as e:
        return cli_envelope.emit_error('gherkin', str(e))
    except GherkinRunError as e:
        return cli_envelope._emit(gherkin_error_envelope(
            str(e), "run_error"))


def _gherkin_import_cache_gate(args: argparse.Namespace,
                               root: str | None = None) -> int | None:
    """A-BUG-06：导入缓存不全又没走成导入引导时（GQT_AUTO_IMPORT=0 显式
    关断），失败原因指向导入缓存缺失本身——不再只有 validator 的
    `V2: harness smoke_check red`（A-081 起点）。非 Godot 目录无此门。
    `root` 缺省用 `args.project_root`（CR-2：directory 形态传实际根）。"""
    from .gutexec import SlotProvisionError, require_import_cache

    try:
        require_import_cache(
            root if root is not None else args.project_root)
    except SlotProvisionError as e:  # CR-4：只收缓存判据失败，不吞意外
        return cli_envelope.emit_error('gherkin', str(e))
    return None
