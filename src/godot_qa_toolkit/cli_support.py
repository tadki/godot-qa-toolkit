"""SEE-1772 §SPEC-001：cli 入口层的共享契约与信封辅助。

从 cli.py 抽出的跨域共用面：统一 JSON 输出（_emit）、统一失败信封
（_error_envelope）、godot 二进制/项目根/导入引导三道契约门、用量退出、
intolerant 配置装载与 gd 目标枚举辅助。域模块经 ``cli_support.X`` 晚绑定
调用（patch 缝在定义模块命名空间生效；gutrun 的懒导入经 cli 再导出面
不受影响）。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

from pathlib import Path

from .grammar_override import GrammarDriftError


def _godot_bin_ready(project_root: Path,
                     cmd: str | None = None) -> tuple[str, bool, str]:
    """§SPEC-075/076/078：解析 godot 启动命令并做同源启动校验（存在性+
    执行位+exec-format+shebang 解释器）——校验条件与子进程实际拉起条
    件一致。核心实现为 gutexec.engine.godot_launch_issue（§SPEC-078 M3
    同源：measurement 与 mutation/measure coverage/gherkin 共用同一校验函数）。

    - 相对路径按子进程 cwd（= project_root）解析后校验（消除 CLI cwd
      与子进程 cwd 的漂移窗口，R32-M 形态 1）；
    - 裸名走继承 PATH 查找（与 subprocess 语义一致，§SPEC-077）；
    - 「有执行位但内容不可执行」及「#! 头解释器不可用」→ 拒绝
      （R32-M 形态 2 + §SPEC-078 M1——OS exec 会抛裸 traceback）。
    返回 (cmd, ok, reason)；reason 仅供诊断消息。cmd 参数供测试注入。"""
    from .gutexec.engine import godot_command, godot_launch_issue

    if cmd is None:
        cmd = godot_command()
    _, reason = godot_launch_issue(str(project_root), cmd)
    return cmd, not reason, reason

def _emit_godot_unavailable(tool: str, cmd: str, reason: str = "") -> int:
    detail = f": {reason}" if reason else ""
    return _emit({"tool": tool, "ok": False,
                  "summary": {"error": f"godot binary not found or not "
                                       f"executable: {cmd}{detail} "
                                       f"(set GQT_GODOT_BIN or --godot-bin)"},
                  "failures": [{"reason": "godot binary unavailable"}]})

def _emit(result: dict) -> int:
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0 if result["ok"] else 1

def _error_envelope(tool: str, msg: str) -> dict:
    """统一失败信封（tool / ok=false / summary.error / failures[].reason）。
    键序即 stdout 键序——各叶子命令的具名失败出口共用此同形构造；
    summary.error 与 failures[].reason 文案不同的出口（如 registry-diff
    形态拒绝）不在此形内，保持就地构造。"""
    return {"tool": tool, "ok": False,
            "summary": {"error": msg},
            "failures": [{"reason": msg}]}

def _lark_unexpected_input() -> "tuple[type, ...]":
    """lark 解析异常族（UnexpectedCharacters/UnexpectedToken 的公共基类）。

    延迟导入保持 §SPEC-114 最小 CI 面（gdtoolkit/lark 缺席环境不因本
    except 分支收集失败）。"""
    from lark.exceptions import UnexpectedInput
    return (UnexpectedInput,)

def _apply_godot_bin_or_contract(tool: str, args: argparse.Namespace) -> int | None:
    """§SPEC-1525-002：--godot-bin 命令级覆盖注入（> GQT_GODOT_BIN > PATH），
    显式配置错误 → 统一 JSON 错误契约（ok:false，与既有 BinaryConfigError
    出口同形态）。返回 None 表示继续派发；返回 int 为已完成的错误响应。

    修复轮 F-1/F-2（hardener 上报）：注入后立即 refresh 重判——(a) 显式 env
    非法路径在此早验证并转契约，先于 gherkin/measure coverage 的 GUT/重放等任何其他
    校验（不得被掩盖、不得裸 traceback，与 mutation 同形态）；(b) 同进程切换
    二进制后 binary kind 必须重钉，--path 形态与 timing 键成分取覆盖后真实
    类型（与 mutation 既有 refresh 语义对齐）。"""
    from .gutexec.engine import (
        BinaryConfigError,
        apply_godot_bin_override,
        detect_binary_kind,
        resolve_env_godot_bin_relative,
    )

    try:
        # §SPEC-078 M2：flag/env 显式相对路径统一在入口按子进程 cwd
        # （project_root）解析校验——project-only 有效配置不得按 CLI
        # cwd 误拒；解析后的绝对路径写回 env 供后续链与子进程共用。
        # 无 project_root 的直调方（F-1/F-2 单元契约）保持原语义。
        project_root = getattr(args, "project_root", None)
        base_dir = str(project_root) if project_root is not None else None
        apply_godot_bin_override(getattr(args, "godot_bin", None),
                                 base_dir=base_dir)
        if base_dir is not None:
            resolve_env_godot_bin_relative(base_dir)
        detect_binary_kind(refresh=True)
    except BinaryConfigError as e:
        return _emit({
            "tool": tool,
            "ok": False,
            "summary": {"error": str(e)},
            "failures": [{"reason": str(e)}],
        })
    return None

def _resolve_project_root_or_contract(tool: str, args: argparse.Namespace,
                                      *, target: str | None = None) -> int | None:
    """§SPEC-019：统一项目根解析（显式优先 → 目标/CWD 向上发现）。

    成功时把解析结果写回 `args.project_root`（后续链路沿用字符串形态），
    失败时返回已发布的 JSON 错误码（fail-loud）。"""
    from .projectroot import ProjectRootError, resolve_project_root

    try:
        root = resolve_project_root(getattr(args, "project_root", None),
                                    target=target)
    except ProjectRootError as e:
        return _emit({"tool": tool, "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    args.project_root = str(root)
    return None

def _bootstrap_import_or_contract(tool: str, args: argparse.Namespace,
                                  root: str | None = None) -> int | None:
    """零配置：新鲜检出缺 `.godot` 时自动导入一次（失败 fail-loud）。

    `root` 缺省用 `args.project_root`；gherkin 的 `directory` 位置参数
    形态传入实际项目根（CR-2：引导作用的根与引擎运行的根一致）。"""
    from .projectroot import ImportBootstrapError, ensure_import_cache

    try:
        ensure_import_cache(root if root is not None else args.project_root,
                            godot_bin=getattr(args, "godot_bin", None))
    except ImportBootstrapError as e:
        return _emit({"tool": tool, "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    return None

def _gherkin_import_cache_gate(args: argparse.Namespace,
                               root: str | None = None) -> int | None:
    """A-BUG-06：导入缓存不全又没走成导入引导时（GQT_AUTO_IMPORT=0 显式
    关断），失败原因指向导入缓存缺失本身——不再只有 validator 的
    `V2: harness smoke_check red`（A-081 起点）。非 Godot 目录无此门。
    `root` 缺省用 `args.project_root`（CR-2：directory 形态传实际根）。"""
    from .mutation.shadow import SlotProvisionError, require_import_cache

    try:
        require_import_cache(
            root if root is not None else args.project_root)
    except SlotProvisionError as e:  # CR-4：只收缓存判据失败，不吞意外
        return _emit({"tool": "gherkin", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    return None


# `<file>#<lines>`：行级地址写法（file 必须以 .gd 结尾，spec 为单行/区间/多段）。

def _usage_exit(message: str) -> int:
    """§5 用法/装载错误档：stderr 可读提示，stdout 无 JSON，exit 2。"""
    print(f"gqt: usage error — {message}", file=sys.stderr)
    return 2

def _load_intolerant_config(it_path, tool: str = "measure.run") -> tuple:
    """`--intolerant-tests` 装载与形态校验。返回 (error_payload, config)：
    error_payload 非 None 即调用方 `_emit` 后终止；未请求时两者皆 None。
    tool 参数定信封的 tool 名（measure.run 与 mutation 同名校旗标共用
    同一校验——SEE-1667 §SPEC-016(2)）。"""
    if not it_path:
        return None, None
    try:
        it_doc = json.loads(Path(it_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return ({"tool": tool, "ok": False,
                 "summary": {"error":
                             f"intolerant-tests load failed: {e}"},
                 "failures": [{"reason":
                               f"intolerant-tests load failed: "
                               f"{e}"}]},
                None)
    if not isinstance(it_doc, dict):
        return ({"tool": tool, "ok": False,
                 "summary": {"error":
                             "intolerant-tests must be an object "
                             "with optional tests/coverage_"
                             "limitations arrays"},
                 "failures": [{"reason": "intolerant-tests "
                                         "malformed"}]},
                None)
    # SEE-1667 §SPEC-016(2) + 复核第四批顺手项：入口复用建图腿的唯一
    # 解析器（orchestrator._parse_intolerant_config，§SPEC-065 全量校验
    # 含 gherkin_scenarios/退役键拒绝）——形态不符在入口即拒，不等建图
    # 腿；单一校验出处，不再手写第二份。
    from .measurement.orchestrator import MeasurementError
    from .measurement.orchestrator import _parse_intolerant_config
    try:
        _parse_intolerant_config(it_doc)
    except MeasurementError as e:
        return ({"tool": tool, "ok": False,
                 "summary": {"error": f"intolerant-tests malformed: {e}"},
                 "failures": [{"reason": f"intolerant-tests malformed: "
                                         f"{e}"}]},
                None)
    return None, it_doc

def _gd_targets_under_roots(roots: list[Path]) -> list[str]:
    targets = sorted({str(p) for root in roots
                      for p in root.rglob("*.gd") if p.is_file()})
    return targets
