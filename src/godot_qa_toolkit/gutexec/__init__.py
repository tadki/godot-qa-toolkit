"""gutexec —— GUT 执行层叶包（SEE-1658 总计划核心点 A / SEE-1679 M3）。

通用启动与 GUT 执行能力的唯一物理落点：不 import 任何业务包
（mutation / measurement / gherkin / coverage）——依赖方向摆正
（业务包消费本包，本包零反向依赖）。

模块面（定案）：
- ``engine``    启动层：二进制解析、spawn、并发闸、一次性隔离环境；
- ``workspace`` 影子槽克隆原语、导入缓存判据、导入预热证明；
- ``types``     Selection / RunRequest / RunResult / LegResult / 错误族；
- ``cold``      冷通道：选面→argv、``run_once``、tail 组帧；
- ``resident``  常驻会话（原 WorkerSession）；
- ``host_gd``   宿主 GDScript 常量与执行协议（marker / chunk / wait）；
- ``parse``     GUT 输出判定原语（原 mutation/gutrun）。

入口（定案三入口中 M3 落地两个；``run_legs`` 的路由与等价门按定案留在
mutation，M7 调用点迁移时随第二个消费者评估下沉）：
- ``run_once(request)``     冷通道，一次进程，权威；
- ``open_session(...)``     常驻会话（``WorkerSession`` 工厂）。

旧命名空间的兼容面（零行为抽取的同义词转发）：``mutation.inject`` /
``mutation.godot_gate`` / ``mutation.prewarm_proof`` 经 sys.modules 指向
本包定义模块（同一模块对象，模块全局补丁链逐条命中权威对象）；
``mutation.gutrun`` / ``mutation.shadow`` / ``mutation.killbail``（协议面）/
``mutation.directdrive``（GD 常量）/ ``mutation.worker_session`` /
``gherkin.isolation`` 经再导出转发。
"""

from .engine import (  # noqa: F401 — 启动层公共面
    BinaryConfigError,
    ENV_GODOT_BIN,
    ENV_MUTATION_CFG,
    GlobalGodotGate,
    ENV_GLOBAL_SLOTS,
    IsolationProvisionError,
    apply_godot_bin_override,
    cleanup_temp_files,
    detect_binary_kind,
    forget_temp,
    godot_command,
    godot_launch_issue,
    godot_project_path,
    isolated_godot_env,
    IR_OVERRIDE_ENV,
    make_user_dir,
    mutant_env,
    register_temp,
    spawn_godot,
)
from .parse import (  # noqa: F401 — GUT 输出判定
    GUT_SCRIPT_RES_PATH,
    _looks_like_godot_launch_failure,
    _parse_failing_tests,
    executed_script_headers,
    parse_failures_with_scripts,
    script_evidence,
)
from .types import (  # noqa: F401 — 接口类型
    LegResult,
    RunRequest,
    RunResult,
    Selection,
)
from .cold import _gut_extra_args, run_once  # noqa: F401
from .resident import WorkerLegResult, WorkerSession  # noqa: F401
from .workspace import (  # noqa: F401 — 工作区层
    SlotProvisionError,
    create_slot,
    guard_baseline_root,
    prewarm_with_proof,
    reissue_after_drift,
    require_import_cache,
)


def open_session(*args, **kwargs) -> WorkerSession:
    """常驻会话入口（定案三入口之一）：等价于直接构造 ``WorkerSession``。"""
    return WorkerSession(*args, **kwargs)


__all__ = [
    "BinaryConfigError", "ENV_GODOT_BIN", "ENV_MUTATION_CFG",
    "ENV_GLOBAL_SLOTS", "GlobalGodotGate", "IsolationProvisionError",
    "SlotProvisionError", "IR_OVERRIDE_ENV", "GUT_SCRIPT_RES_PATH",
    "apply_godot_bin_override", "cleanup_temp_files", "create_slot",
    "detect_binary_kind", "forget_temp", "godot_command",
    "godot_launch_issue", "godot_project_path", "guard_baseline_root",
    "isolated_godot_env", "make_user_dir", "mutant_env",
    "open_session", "parse_failures_with_scripts",
    "prewarm_with_proof", "register_temp", "reissue_after_drift",
    "require_import_cache", "run_once", "script_evidence", "spawn_godot",
    "WorkerLegResult", "WorkerSession", "RunRequest", "RunResult",
    "Selection", "LegResult", "_gut_extra_args",
    "_looks_like_godot_launch_failure", "_parse_failing_tests",
    "executed_script_headers",
]
