# GUT 执行层 `gutexec`（架构现状）

> **源码边界**：`src/godot_qa_toolkit/gutexec/`
> **关联契约**：[gut-and-doctor.md](../contracts/gut-and-doctor.md)（`gqt gut run`），[mutation-execution.md](../contracts/mutation-execution.md)（变异的执行机制），[envelope.md](../contracts/envelope.md)（等待上限与写入边界）
> **关联决策**：[ADR-0008](../adr/0008-unified-gutexec-execution-layer-and-gut-run.md)（统一执行层）、[ADR-0006](../adr/0006-resident-worker-channel-with-reset-and-equivalence-gates.md)（worker 通道）、[ADR-0013](../adr/0013-prewarm-freshness-proof.md)（导入预热证明）、[ADR-0029](../adr/0029-ledger-key-immutable-objects-and-transition-gates.md)（账本与执行隔离槽）；落点见[文档索引](../README.md)
> **核对基准**：2026-12-26，源码 `39493b13`。本文只写此刻为真的结构，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：解析 Godot 二进制、创建 Godot 进程、提供一次性隔离环境与跨进程并发闸；把「选面」投影成冷通道 argv 或常驻通道请求；提供冷通道、常驻会话与带路由的统一入口三个入口；影子槽的克隆原语与导入预热证明；归属测量的固定执行隔离槽与增量实拷同步（`exec_slot.py`，见 §2.6）；诊断透传的解析与通道适配（单点 `diagnostics.gut_diagnostics`，见 §2 模块表）；GUT 诊断累积面的单持有者（`diagnostics_ledger.py`，按域分桶，见 §5.1）。
- **不负责**：变异体的生成、判定、击杀即停与路由语义（在 `mutation/`）；地图维护编排（在 `attrmap/`）与测量执行（在 `measurement/`）；输出键的精确定义（归关联契约）。

## 2. 结构与数据流

```mermaid
flowchart TB
    CALLER["业务包与 gutrun.py"] --> LEGS["run_legs：统一入口"]
    CALLER --> COLD["run_once：冷通道"]
    LEGS --> SESSION["open_session：常驻会话"]
    LEGS --> COLD
    SESSION --> WORKER["resident：WorkerSession 与 ResidentSession"]
    COLD --> ENGINE["engine：二进制解析、进程创建、并发闸、隔离环境"]
    WORKER --> ENGINE
    COLD --> FACE["cold：选面到 argv 的投影"]
    WORKER --> FACE
    COLD --> PARSE["parse：GUT 输出判定"]
    WORKER --> PARSE
    COLD --> WS["workspace：导入缓存判据"]
    SESSION --> WS
    ENGINE --> DIGEST["digest.py"]
    CALLER -.-> LEDGER["diagnostics_ledger：GUT 诊断累积面，按域分桶"]
    CALLER --> SLOT["exec_slot：执行隔离槽"]
    SLOT --> ENGINE
```

读图：业务包拉引擎经三个入口之一，最终落到 `engine.py` 原语；选面投影与输出判定冷、常驻共用。虚线为业务包直读写 `diagnostics_ledger`（§5.1）；实线的 `exec_slot`（§2.6，测量腿直调取槽同步）模块级依赖 `engine`；`workspace` 克隆原语仍由建工作区时调用。

| 模块 | 承载 |
|---|---|
| `engine.py` | 四个进程创建原语（`spawn_godot`、`run_godot`、`spawn_resident_worker`、`spawn_worker_engine`）、`GlobalGodotGate`、`isolated_godot_env`；二进制定位与校验在 `gutexec/paths.py`，临时文件登记与 `make_user_dir` 在 `gutexec/isolation.py` |
| `cold.py` | 选面到 argv 的投影、`run_once`、输出尾部组帧 |
| `resident.py` 与 `_resident_std.py` | `WorkerSession`（spawn 一次、逐腿执行、致命即停）与标准会话形态 `ResidentSession` |
| `workspace.py` 与 `_prewarm.py` | `create_slot`、导入缓存判据、`Workspace`、导入预热证明 |
| `parse.py` | 拉起失败甄别、失败名与失败对解析、执行账、Run Summary 计数 |
| `types.py` | `Selection`、`RunRequest`、`RunResult`、`LegSpec`、`RoutePolicy`、`EquivalenceGate`、`LegsResult` 与错误族 |
| `face.py` | GUT 选面判据与脚本枚举（`gqt gut run` 的分片枚举单源）；`is_gut_executed` 判定单个脚本是否 GUT 会当测试执行，`map_decision` 的测试车道成员资格与 `gdself` 闭包的终端都取这一定义 |
| `host_gd.py` | 引擎侧宿主 GDScript 常量与宿主和 Python 之间的 marker 协议 |
| `diagnostics.py` | 诊断透传的唯一公用入口 `gut_diagnostics(stdout, stderr, …)`：解析单源 `parse.extract_gut_diagnostics`；两种通道形态——分离两路（引擎块只从 stderr）与合流腿日志（引擎块从 stdout），条目同形 `{source, level, text, script?}`。所有跑 GUT 的路径都调它，不各自接一套 |
| `diagnostics_ledger.py` | GUT 诊断累积面的唯一持有者：真身 `_LEDGERS` 按 `mutation` / `measurement` / `gherkin` 三个域分桶，只经显式接口读写（§5.1）；只依赖标准库 |
| `exec_slot.py` | 归属测量的固定执行隔离槽与槽位租约：`acquire_exec_slot`、`acquire_synced_exec_slot`、`sync_slot_tree`、`rep_env_for`、`leg_env_for_xdg`、`real_root_of`、`IsolationSlot` 与 `SlotSyncError`（§2.6）；只依赖标准库与包内 `engine`（守 D1） |

### 2.1 三个入口

| 入口 | 做什么 | 约束 |
|---|---|---|
| `run_once(request)` | 冷通道：一次进程跑一批 GUT，结果是权威的 | 标准入口把腿超时映射为 `RunResult(status="timeout", rc=None)`，rc 为 0 且没有 GUT 测试流证据映射为 `not_run`；`raise_on_timeout=True` 时 `TimeoutExpired` 原样上抛 |
| `open_session(workspace, …)` | 在槽工作区上开常驻会话，返回 `ResidentSession`（`run(request)`、`close()`，支持 `with`） | 只接受 `Workspace.slot`；带插桩钩子的请求拒绝常驻 |
| `run_legs(workspace, selection, legs, policy, equivalence, …)` | 统一入口：逐腿路由、过等价门，被拒的腿回退冷通道；返回 `LegsResult`（`legs`、`transports`、`gate_events`） | 路由权威与等价门都经回调注入，本包没有路由语义 |

`RunResult.status` 有七个取值：`passed`、`failed`、`timeout`、`launch_error`、`run_error`、`not_run`、`gate_wait_timeout`。`run_once` 另有一条原样参数通道：`raw_gut_args` 非 `None` 时 `selection` 不消费，GUT 参数按调用方给的次序原样透传，导入缓存与 GUT 入口脚本两项前置归调用方。

一次 `gqt gut run` 的常驻分片：

```mermaid
sequenceDiagram
    participant C as gutrun.py
    participant G as run_legs
    participant R as ResidentSession
    participant E as engine
    C->>G: run_legs（槽工作区、选面、分片腿）
    loop 每条腿
        G->>G: 路由判定（硬路由冷、路由权威、等价门）
        G->>R: 首条常驻腿时开会话
        R->>E: 占一个闸槽并拉起引擎
        R-->>G: RunResult
        G->>G: 等价门回执
    end
    G-->>C: LegsResult，自建会话在任何退出路径都关闭
```

### 2.2 选面投影

`Selection(tests_glob, scripts, recurse)` 是冷 argv 与常驻请求的共同投影源。约定是两侧要么跑同一集合，要么冷通道具名拒绝（`ColdSelectionUnsupportedError`），拒绝发生在 argv 投影期，先于插桩钩子与引擎拉起。

| 选面 | 冷通道 | 常驻通道 | 结果 |
|---|---|---|---|
| `tests_glob=None`，`recurse` 为 `None` 或 `True` | `-gdir=res://tests/ -ginclude_subdirs` | 递归 | 等价 |
| `tests_glob=None`，`recurse=False` | 具名拒绝：审计面恒递归 | 非递归 | 冷通道拒绝 |
| 目录，`recurse=None` | `-gdir=<dir>`，是否递归随项目 `.gutconfig.json` | 读同一份配置、同一条规则 | 等价 |
| 目录，`recurse=True` | `-gdir=<dir> -ginclude_subdirs` | 递归 | 等价 |
| 目录，`recurse=False` | 具名拒绝：GUT 没有强制关闭递归的旗标 | 非递归 | 冷通道拒绝 |
| `tests_glob` 以 `.gd` 结尾 | `-gdir=res://tests/ -gselect=<词干> -ginclude_subdirs` | `add_script` 精确执行 | 等价 |
| `scripts` 恰有一个 `.gd` | 同上，`tests_glob` 不消费 | `tests_scripts=[…]` | 等价 |
| `scripts` 有多个，或唯一的脚本不是 `.gd` | 具名拒绝：多脚本精确面冷通道表达不了 | `tests_scripts=[…]` | 冷通道拒绝 |

依据：`gutexec/cold.py::_cold_face_argv` 与 `gutexec/types.py` 的 `Selection` 注释。

### 2.3 `run_legs` 的路由规则

1. 带 `pre_run_scripts`、`extra_argv`、腿级 `env_extra` 或 `isolation` 的腿恒走冷通道。这些字段在冷腿上原样生效，不被静默丢弃。
2. `RoutePolicy.allow_resident(spec)` 未注入或未放行即冷，缺省 fail-closed。
3. `EquivalenceGate.before_resident` 返回原因串，本腿回退冷通道，原因进 `gate_events`；`after_leg` 的否证事件如实回传，处置归调用方。
4. 缺省在首条常驻腿上惰性开会话，任何退出路径（含腿异常）都保证关闭。注入 `session` 时由调用方持有生命周期，它必须开在同一个 `Workspace` 上，否则抛 `WorkspaceMismatchError`。
5. 冷腿的闸锚是 `workspace.gate_anchor`：显式 `gate_root`，否则真实仓根。

### 2.4 隔离、并发闸与等待上限

- **一次性隔离环境**：`isolated_godot_env()` 为每次拉起建一个 `gqt-godot-iso-<pid>-<token>` 根，设 `HOME`、`XDG_*`、`TMPDIR`，退出即销毁；进入时清扫 pid 已死的陈旧根。继承父环境时默认剥离 `GQT_GHERKIN_IR_OVERRIDE`。
- **`isolation` 取值**：`None` 继承宿主环境；`"fresh"` 用一次性环境；其余取值抛 `UnknownIsolationModeError`，校验先于任何副作用。
- **常驻会话的隔离**：每个会话有私有的 `user://` 目录。会话承载不了的字段具名拒绝，不静默降级：`isolation`、逐腿 `env_extra`、与会话不一致的 `timeout_s`、`gate_root`、`project_root`、非缺省宿主脚本、原样参数。
- **常驻宿主预检与装载失败**：`gut run` 的常驻请求在宿主侧逐个校验清单，把装载不了的脚本（`load()` 为 null 或 `can_instantiate()==false`）剔出执行清单并经腿响应 `scripts_dropped` 回传，其余照跑（冷通道由 GUT 自跳，两通道结果一致）；mutation 腿保持既有的具名 fail-fast 拒片语义（由请求的 `drop_unloadable` 形态区分）。宿主未回写响应就退出时该腿记 `run_error` 并具名 `host_exit_no_response`，`elapsed_s` 如实。
- **并发闸**：`GlobalGodotGate` 在 `<root>/.qa-cache/gqt-godot-slots/` 上以 flock 占槽，容量由 `GQT_GLOBAL_GODOT_SLOTS` 调整，缺省 `max(2, cpu//2)`。`fcntl` 缺失或槽目录建不出、加锁失败时告警一次后放行。
- **等待上限**：等槽上限缺省推导为 `max(60, 4 × 腿超时)` 秒，`GQT_GATE_WAIT_TIMEOUT_S` 显式覆盖；超限抛 `GateWaitTimeoutError`，冷通道转成 `RunResult(status="gate_wait_timeout", rc=None)`，不计通过。
- **性能预算**：有活动租约时引擎拉起先过性能模块的引擎门（进程本地 credit，不足时 `extra_engine` 补额短等），再进 `GlobalGodotGate`；无活动租约直通。模块结构、接入面与机器级账本见 [perf.md](perf.md)。
- **进程形态**：引擎子进程一律独立进程组，超时整组回收；POSIX 上设置父进程死亡信号，gqt 进程被杀时引擎随之消亡。

### 2.5 影子槽与导入预热证明

- **影子槽**：`create_slot` 以硬链接克隆项目树，`.godot` 整树实拷贝，排除 `.git` 与 `.qa-cache`；建槽前先写 `.qa-cache/.gitignore`。
- **导入缓存判据**：`require_import_cache` 要求 `.godot` 下三个导入产物俱在才放行，缺 `project.godot` 的工程不设这道门。
- **导入预热证明**：`prewarm_with_proof` 只在「项目输入摘要与 `.godot` 输出封印都和证书逐位一致」时跳过导入；否则先让旧证失效，连续导入两次且两次摘要相同才签发新证。`GQT_PREWARM_SENTINEL` 是始终导入的逃生门。`guard_baseline_root` 在基线启动前对执行根重算两个摘要并与证书比较，`reissue_after_drift` 用于漂移后的重签。

### 2.6 归属测量隔离槽（`exec_slot.py`）

`exec_slot.py` 为地图建图与增量续新腿提供固定目录复用的实拷贝执行隔离槽（D12）；不同于 `workspace.create_slot` 的硬链接克隆槽，槽内同步文件均为独立 inode。

- **目录与池容**：`<root>/.qa-cache/gqt-exec-slots/<group>/slot-<i>`（建图腿 `group="map-<arm>"`，增量腿 `incr-gut`/`incr-gherkin`）；池容 `pool_size = max(1, engine.slot_capacity())`（同源 `GQT_GLOBAL_GODOT_SLOTS`，可传 `pool_size_override`）。租约建立时写槽内 `SLOT_MARK`（`.gqt-exec-slot.json`：`{"real_root","group","index"}`）；`<root>/.qa-cache/gqt-exec-slots/.gitignore` 不存在时写 `*`（带换行，写失败吞 `OSError`）。
- **租约与锁顺序**：`acquire_exec_slot` 在 `<group>/slot-<i>.lease` 上 `flock(LOCK_EX|LOCK_NB)` 每 0.05s 轮询，上限缺省 `600s`（`wait_timeout_s` 优先），超限抛 `engine.GateWaitTimeoutError`（含 `cap_s`/`source`）；`finally` 释放时 `LOCK_UN` 后 `fd.close()`。`fcntl` 缺失或全部租约文件 `open` 失败（`OSError`）降级为无租约 `slot-0`（`_fallback_slot`），仅文件被占用则继续等待。锁顺序：槽租约 → `GlobalGodotGate`（`gate_root` 经 `real_root_of`/`IsolationSlot.gate_root` 解析回真实根）；账本 `heads.json.lock` 不与槽租约嵌套。
- **同步**：`sync_slot_tree` 按 `<group>/.manifests/slot-<i>.json` 的源 `[size, mtime_ns]` 增量实拷：未变且槽内 size 相符计 `skipped`，变更/新增经 tmp+`fsync`+`os.replace` 计 `copied`，源删删槽内 manifest 项计 `removed`（`deleted` 同值），槽内引擎自生文件不清；排除 `.git`/`.qa-cache`/`__pycache__`/`tests/reports/junit_report.xml`/`.gqt-exec-slot.json`，`.godot` 同口径覆盖。symlink 解引用实拷（`(st_dev, st_ino)` 环守卫）；悬空链接父目录可写时跳过计 `dangling_links_removed`、只读时抛 `SlotSyncError`。返回六键 `{copied, skipped, removed, deleted, symlinks_dereferenced, dangling_links_removed}`。`acquire_synced_exec_slot` 合并取租约与一次同步，yield `(slot, 披露)`。
- **环境与接线**：`rep_env_for` 对含 `SLOT_MARK` 的槽根给槽内 `HOME`/`TMPDIR`（`.qa-exec-env/{home,tmp}`）和本轮 `XDG_DATA_HOME`（`.qa-exec-env/xdg/runs/<run_uuid>`），非槽根给 `mkdtemp` XDG（仅设 `XDG_DATA_HOME`）。建图腿 `arms_exec.py` 的 `_run_shard_leg` 经 `acquire_synced_exec_slot` 执行，`shadow_instrument=True`（归属建图强制）时槽内插桩，`slot_disclosure` 进臂 `shadow_disclosure`；`shadow_instrument=False` 仍在源树插桩并 `finally` 恢复。增量腿 `increment_runner.py`（延迟 import）经 `acquire_exec_slot`+`sync_slot_tree` 把插桩/备份写进槽内并 `finally` 还原清钩子/备份，env 用 `mkdtemp` 的 `XDG_DATA_HOME`/`HOME`/`TMPDIR`，`gate_root` 取 `real_root_of(slot.root)`。
- **异常出口**：建图腿 `SlotSyncError`→`MeasurementError`、`GateWaitTimeoutError`→`gqt_status="gate_wait_timeout"`、`rc=None` 的 rep（`_classify_rep_problem` 归 `capped` 桶）；增量 GUT 腿两者均转 `MeasurementError`（超时前缀 `gate_wait_timeout: `）；增量 Gherkin 腿两者均转 `GherkinRunError`（超时前缀 `gate_wait_timeout: `），在 `refresh` 内包成 `renewal pipeline failed (GherkinRunError): ...`（`MapContractError`）。

## 3. 依赖与红线

| 红线 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| Godot 进程只由 `gutexec/engine.py` 创建 | 标准库 | 其它任何文件里的进程创建 | `tests/unit/lint_rules_see1658_s8.py`（S8），放行文件只有 `engine.py`，豁免清单为空 |
| `gutexec` 不 import 业务包 | 标准库、包内子模块与 `digest` | `mutation`、`measurement`、`attrmap`、`gherkin`、`coverage`、`risk`、`registry`、`complexity`、`arch` 与入口层 | `tests/unit/lint_rules_see1771.py`（D1），由 `tests/unit/test_atomization_lint_see1771.py` 执行；模块级与函数内延迟 import 同查 |
| 选面在冷、常驻两侧同集合或具名拒绝 | — | 静默跑成另一个集合 | `tests/unit/test_gutexec_selection_contract_see1679.py`（27 格逐格断言） |
| 带插桩钩子的腿只走冷通道 | — | 给常驻补钩子通道或静默改道 | `tests/unit/test_gutexec_run_legs_see1679.py`、`tests/unit/test_gutexec_resident_session_see1679.py` |
| 自建会话的任何退出路径都关闭 | — | 引擎泄漏到调用方之外 | `tests/unit/test_gutexec_run_legs_see1679.py` |
| 包 `__all__` 只含公共名 | — | 下划线私有名入 `__all__`；包外消费私有能力不经定义模块（`parse`/`cold`）或未转正公共名（`engine.resolved_godot_path`） | `tests/unit/lint_rules_see1772.py`（L1，src/ 全树） |
| GUT 诊断累积面只有一个持有者模块 | `diagnostics_ledger.py` 的显式接口与登记在案的退役别名 | 业务包另起模块级累积面（有写点，名字含 `_GUT_DIAGNOSTICS` 或 `GUT_DIAGNOSTICS_LEDGER`） | `tests/unit/lint_rules_see1773.py`（E3），由 `tests/unit/test_atomization_lint_see1773.py` 执行 |

## 4. 关键状态与副作用

| 读写目标 | 操作 | 生命周期与清理 |
|---|---|---|
| 进程内 GUT 诊断累积面（`diagnostics_ledger.py::_LEDGERS`，按域分桶） | `record` / `snapshot` / `take` / `take_merged` / `merge_scope` / `clear` | 各命令入口清空本域的桶，出口取走或复制（§5.1）；并行分片在子进程里各自累积，经结果键 `_gut_diag_transfer` 回传父进程 |
| `<root>/.qa-cache/gqt-godot-slots/slot_<i>.lock` | 占槽与释放 | 进程退出即释放，文件不删 |
| `<root>/.qa-cache/.gitignore` | 建槽前写 | 不存在或内容不是 `*` 时覆写，写失败即失败 |
| 影子槽树（`mutation-pool/slots/` 或系统临时目录） | 建、填充、删除 | 由 `mutation/shadowpool.py` 与 `gutrun.py` 管理，见 [artifacts-and-cache.md](artifacts-and-cache.md) |
| `<root>/.qa-cache/gqt-prewarm/` | 写证书与锁 | 输入或输出漂移即失效重签 |
| 一次性隔离根、进程私有 `user://` 目录 | 建、销毁 | 退出即销毁或由调用方删除，逐项见 [artifacts-and-cache.md](artifacts-and-cache.md) |
| 进程内临时文件登记表 | 登记与删除 | 正常路径 `finally` 删除，`atexit` 兜底 |

## 5. 消费方清单

依据：AST import 扫描，2027-01-02，`dc3ba5b8`；「入口」列写该消费方实际用到的本包成员。

| 消费方 | 用到的入口或原语 |
|---|---|
| `gutrun.py`（`gqt gut run`） | `run_legs`、`open_session`、`create_slot`、`face`、`engine` |
| `mutation/runner.py`、`runhelp.py` | 冷腿外壳 `_run_gut_on_project` 调 `cold.run_once`，经 `RunRequest` 的接缝注入口传入补丁面；另用 `parse` 与 `types` |
| `mutation/worker_channel.py` | 常驻通道：`engine`、`resident`；导入时向 `resident` 注册自己的接缝命名空间 |
| `mutation/shadowpool.py`、`planning_baseline.py`、`executor.py` | `create_slot`、导入预热证明、`engine` 与 `parse` 的延迟导入 |
| `mutation/shadow.py`、`directdrive.py`、`killbail.py` | 再导出 `workspace` 与 `host_gd` 的成员 |
| `mutation/identity.py`、`plancheck.py`、`reporting.py` | `engine` 或 `parse`（部分延迟） |
| `measurement/shadowio.py` | 建图原语 `_run_one_gut`：经 `RunRequest.raw_gut_args` 走原样参数通道 |
| `measurement/orchestrator.py` | 模块级 `engine`、`env_config`；延迟 `perf`、`diagnostics_ledger` |
| `measurement/recipe.py` | 模块级 `env_config`；延迟 `engine`、`godot_bin_slot` |
| `measurement/classify.py` | 模块级 `face` |
| `measurement/increment_verdict.py` | 延迟 `parse` |
| `measurement/increment_runner.py` | 模块级 `godot_bin_slot`、`env_config`；延迟 `exec_slot`、`parse` |
| `attrmap/map_contract.py` | `engine.slot_capacity`（地图分片的全局槽披露，延迟导入） |
| `gherkin/` 的 `addon`、`run`、`suite`、`mutate_runner`、`mutate_ir` | `engine`（拉起、常驻引擎、隔离环境）与 `parse` |
| `coverage/runner.py`、`coverage/mapping.py` | `engine`、`paths` |
| `measurement/` 的 `shadowio`、`orchestrator`，`attrmap/map_generate.py`，`mutation/` 的 `runner_support`、`run_lifecycle`、`executor_impl`、`merging`，`gherkin/mutate_runner.py`，`cli_mutation.py` 与 `cli_measure_map.py` | `diagnostics_ledger` 的显式接口（§5.1） |
| `cli.py` 与 `cli_*` 入口域模块（SEE-1772 §SPEC-006/007） | `engine`（`cli_preflight` 模块级取 `detect_binary_kind`；`cli_gherkin`、`cli_measure_coverage`、`cli_mutation` 等延迟导入二进制配置与启动校验） |
| `projectroot.py`、`timing.py`、`fsprobe.py` | 延迟导入 `engine`；`projectroot.py` 另经 `gutexec.require_import_cache` 取导入缓存判据 |
| `gdself.py`、`map_decision.py` | 延迟导入 `face`：`gdself.build_index` 取 `gutconfig_face` 与 `is_gut_executed` 定闭包终端，`map_decision.classify_changes` 取 `is_gut_executed` 定测试车道成员资格；`map_decision.py` 另在模块级导入 `face` 的 `gutconfig_face`、`classify_in_gut_dir` |

### 5.1 GUT 诊断累积面：单持有者，按域分桶（SEE-1768 A5）

解析是单点（`diagnostics.gut_diagnostics`），累积也是单点：`diagnostics_ledger.py` 是唯一持有者，真身 `_LEDGERS` 按 `mutation` / `measurement` / `gherkin` 三个域分桶，各桶是进程内的列表，跨腿同文本去重。业务包只经显式接口读写：`record`（去重并入）、`snapshot`（复制不清）、`take`（取走并清空）、`take_merged`（按给定顺序取走多个桶的去重并集）、`merge_scope`（把来源桶并入目标桶并清空来源）、`clear`。诊断只披露，不参与任何判定。

| 域桶 | 写入 | 每次运行清零 | 投影到输出 |
|---|---|---|---|
| `measurement` | `measurement/shadowio.py::note_leg_diagnostics`，建图与量测腿每腿一次 | `measurement/orchestrator.py::run_measurement` 入口，`cli_measure_map.py::cmd_measure_map_update` 入口 | `run_measurement` 出口 `snapshot` 进报告顶层的 `gut_diagnostics`，不清空；`cli_mutation.py::_map_source_prepare_early`、`cli_mutation.py::_selection_error_payload` 与 `cmd_measure_map_update` 取走后落键 |
| `mutation` | `mutation/runner_support.py` 的 `note_shell_diagnostics`（冷腿与冷直驱）与 `note_leg_diagnostics`（常驻腿）、`note_shadowio_leg_diagnostics`（从 `measurement` 桶吸收）、`executor_impl.py::_merge_chunk_diagnostics`（父层回灌分片带回的诊断） | `mutation/run_lifecycle.py::reset_run_state`，由 `executor.py::run_mutation_files` 与 `executor_impl.py::run_mutation_serial` 入口调用 | `run_lifecycle.py::project_run_diagnostics` 复制，不清空；`cli_mutation.py::_selection_error_payload` 取走；`mutation/merging.py::_with_diag_transfer` 取走后放进分片结果 |
| `gherkin` | `gherkin/mutate_runner.py::_run_gut` 每腿一次，`_drain_worker_diagnostics` 收 worker 通道的缓冲行 | `run_mutate` 入口 | `_land_mutate_diagnostics` 取走后落键 |

跨域吸收只有一条：`attrmap/map_generate.py::measure_map_doc` 在测量执行后调 `merge_scope("measurement", "mutation")`，把 measurement 桶并入 mutation 桶并清空前者，同一段诊断不重复计入。mutation 选面失败的出口用 `take_merged("measurement", "mutation")`：measurement 桶在前，跨桶去重，调用点不得自行拼接。并行分片在子进程里各自累积，经结果里的 `_gut_diag_transfer` 键带回父进程，父层合并后剥离该键，不进输出契约。

三个原模块级名字保留为退役兼容别名，各自绑定本域桶的 list 对象，不重绑：`measurement/shadowio.py::GUT_DIAGNOSTICS_LEDGER`、`mutation/runner_support.py::_LAST_GUT_DIAGNOSTICS`（经 `mutation/runner.py` 再导出）、`gherkin/mutate_runner.py::_LAST_GUT_DIAGNOSTICS`。它们承载既有测试的直接操作面，新代码一律走持有者接口；保留条件与登记见[契约入口](../contract.md)第 3 节。

各命令的落键条件见 [gut-and-doctor.md](../contracts/gut-and-doctor.md)、[measure-run.md](../contracts/measure-run.md)、[measure-map.md](../contracts/measure-map.md) 与 [gherkin.md](../contracts/gherkin.md)。依据：`grep -rn 'diagnostics_ledger\|_ledger_\(record\|snapshot\|take\|clear\|list\)' src/godot_qa_toolkit` 对各读写点的命中（2026-12-21，`fca2b9cb`）。

### 5.2 gherkin 的解析残留（SEE-1768 B2；SEE-1770 §SPEC-003 已收敛）

GUT 输出解析原语已收敛到 `gutexec.parse` 的导出面：运行流行模式文本（`TEST_STREAM_LINE`）与两档编译式（`TEST_STREAM_LINE_RE_MI` / `TEST_STREAM_LINE_RE_M`）、ANSI 剥除两档（`strip_ansi` 单函数 = SGR 档；`ANSI_CSI_RE` = 全 CSI 编译式）只在此一处定义。各判定的输入与匹配口径如下（B2 语义双档保留，见下方保留边界）。

| 判定 | 位置 | 输入 | 匹配口径 |
|---|---|---|---|
| 剥 ANSI | `parse.py::strip_ansi`（单源函数，SGR 档） | — | 只剥 SGR 颜色码 |
| 剥 ANSI | `gherkin/run.py::_strip_ansi`（正则 = `parse.ANSI_CSI_RE`），`gherkin/suite.py` 与 `gherkin/mutate_ir.py` 复用 | — | 剥全部 CSI 转义序列，终字节是任意字母 |
| 启动失败 | `gherkin/run.py::run_suite`、`gherkin/suite.py::run_suite_dir` 调单源 `_looks_like_godot_launch_failure` | 剥过 ANSI | 启动失败特征在场且没有运行证据 |
| 启动失败 | `gherkin/mutate_runner.py` 的 `_run_gut`、`_batch_exempt_baseline` 与 `gherkin/mutate_ir.py` 的 `_mutant_round_error` 调同一原语 | 原始输出，不剥 ANSI | 同上；带色输出上证据匹配不到测试行 |
| 运行证据 | `parse.py::has_run_evidence`（单源；行模式 = `TEST_STREAM_LINE`） | 剥过 ANSI | 大小写不敏感；测试流行或逐测试结果标记 |
| 测试计数 | `gherkin/run.py::_count_executed_tests`（= `TEST_STREAM_LINE_RE_MI`） | 剥过 ANSI | 大小写不敏感；只认测试流行，按测试名去重 |
| 测试计数 | `gherkin/mutate_ir.py::_test_stream_names`（= `TEST_STREAM_LINE_RE_M`） | 剥过 ANSI | 大小写敏感；只认测试流行，按测试名去重 |

保留边界（B2 于 2026-12-20 裁决保留双档、不做语义归一，特征钉 `tests/unit/test_see1770_b2_parse_surface.py`）：两档 ANSI 剥除对非 SGR CSI（清屏、光标移动）判定不同；两档测试计数对大写/混合大小写 `test_` 名判定不同（`run` 计入、`mutate` 不计）。归一属判定变更，需另行提请 Owner 批准。不并入收敛的边界：`coverage/runner.py` 的启动失败判定是与本包刻意不共享的契约冻结面。依据：模式文本与编译式唯一编译点 `grep -n 'TEST_STREAM_LINE\|ANSI_CSI_RE' src/godot_qa_toolkit/gutexec/parse.py`；各消费方按档位导入（`grep -n 'TEST_STREAM_LINE_RE\|ANSI_CSI_RE' src/godot_qa_toolkit/gherkin/`）。

### 5.3 单腿 headless 运行的共享原语（SEE-1768 B3；SEE-1770 §SPEC-003 已提取）

四处同构拉起共用 `gherkin/run.py::_spawn_headless_once`（一次性隔离环境 → 以项目根为锚的并发闸（等待上限取 `gate_wait(timeout_s)[0]`）→ `spawn_godot` 跑 `--headless` 的一个脚本）。原语**不翻译异常**：超时 / 等槽超限 / 二进制配置错误原样上抛，翻译归各消费方；五个引擎原语（iso/gate/spawn/cmd/gate_wait）由调用方显式传入——测试按消费方模块属性打补丁（`run_mod` / `addon_mod` / `mutate_runner` 各自的 `spawn_godot` 等），经单一模块闭包会让补丁失效。`env_extra` 在隔离环境之后并入（mutate 语义）。各消费方差异：

| 位置 | 跑什么 | 失败翻译 |
|---|---|---|
| `gherkin/run.py::run_suite` | `res://addons/gut/gut_cmdln.gd` 加按键选面参数 | 超时与等槽超限各翻译成一条 `GherkinRunError`，文案主体是 `generated suite` |
| `gherkin/suite.py::run_suite_dir` | 同一脚本加 `-gdir=<私有目录>/generated -gexit` | 同上，文案主体是 `private suite dir` |
| `gherkin/mutate_runner.py::_run_gut` | 与 `run_suite` 同一选面；隔离环境上再并入 `env_extra` | 同上，文案主体是 `mutant round` |
| `gherkin/addon.py::run_validator_preflight` | addon 的 `validator.gd` | 抛 `AddonError`：超时、等槽超限与二进制配置错误都收进同一句 `addon validator launch failed (<异常类名>): …`；输出不剥 ANSI，改按退出码与 verdict 判定 |

保留边界：三处 `GherkinRunError` 文案主体逐字不变（落进 `failures[].reason` 的形态见 [envelope.md](../contracts/envelope.md)「等待上限」条与 [gherkin-failures.md](../runbook/gherkin-failures.md)）；`tests/unit/test_see1720_cap_consumers.py` 对 `run.py` / `mutate_runner.py` / `suite.py` 三个文件里 `except GateWaitTimeoutError` 字面量的源码钉保持（捕获仍在消费方）；文案与 seam 行为钉在 `tests/unit/test_see1770_b3_headless_leg.py`。依据：共享原语唯一实现点 `grep -n '_spawn_headless_once' src/godot_qa_toolkit/gherkin/`。

## 6. 已知限制

- 冷通道的单脚本面按词干经 `-gselect` 过滤；工程内同名词干不唯一时可能选中多个物理脚本，`RunResult.executed_scripts` 能区分这种情况。
- 冷通道的计数只认 GUT Run Summary 的 `Totals` 块；汇总块缺席时 `tests_ran`、`pass_count`、`fail_count` 为 `None`，不用文本猜数。
- 常驻会话启动时创建的私有 `user://` 目录，在 `WorkerSession.close()` 里没有显式删除。这是读码结论，未实跑验证。
- 零反向依赖有一处运行时形态：业务侧可以把自己的模块对象注册为常驻会话的接缝命名空间，`RunRequest` 也留有 `spawn`、`command`、`project_path`、`gate` 四个接缝注入口。它们由调用方推入，本包不回指业务包。
- 启动失败判定 `_looks_like_godot_launch_failure`（`gutexec/parse.py`，调用点共用；`coverage/runner.py` 有同名实现）在带色输出上不剥 ANSI 直接匹配运行证据：GUT 全绿只打「N/N passed.」且测试行带颜色前缀时找不到证据，须叠加启动失败词或非零 rc 才触发。未发现现网触发，只登记。
