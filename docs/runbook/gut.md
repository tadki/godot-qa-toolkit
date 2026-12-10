# `gqt gut run` — 跑 GUT 真机测试

`gqt gut run` 是被测项目 GUT 套件的「统一执行入口」一级命令：默认按脚本分片并行，每片经 `gutexec` 执行层跑真实 Godot + GUT，输出一个 JSON 信封。它是将来跑 Godot 真机（GD 测试）的入口，也是执行层 `run_legs` 与 `open_session` 在 `src/` 里的第一个消费者。机器契约见 [contract.md](../contract.md) §4.6；执行层设计见 [mutation-architecture.md](../mutation-architecture.md) §13。

## 典型用法

```bash
# 全审计面（res://tests/ 递归），默认分片并行（jobs = max(2, cpu//2)）
gqt gut run --project-root .

# 单片串行（冷通道，与手动 gut_cmdln 直跑同形；对拍锚）
gqt gut run --project-root . --jobs 1

# 指定一个目录面
gqt gut run --project-root . --tests res://tests/unit/

# 指定若干脚本（可重复、可逗号分隔；多脚本精确面走常驻通道）
gqt gut run --project-root . --tests res://tests/unit/test_a.gd,res://tests/unit/test_b.gd

# 每片超时 300s、指定引擎
gqt gut run --project-root . --timeout 300 --godot-bin /path/to/godot
```

在开发检出里，若 PATH 上的 `gqt` 指向别的树，用模块入口测当前树：

```bash
PYTHONPATH="$PWD/src" python3 -m godot_qa_toolkit.cli gut run --project-root .
```

前置：项目根（`--project-root`，必填）含 `addons/gut/gut_cmdln.gd`；引擎按 **`--godot-bin` > `GQT_GODOT_BIN` > PATH** 解析；导入缓存（`.godot`）不全时按既有零配置引导导入一次。

## 信封与退出码

stdout 恰好一个 JSON，`tool` 恒 `gut.run`，四键 `{tool, ok, summary, failures}`。`summary` 键：`selection` / `plan` / `concurrency` / `totals` / `shards` / `spawns`，有 error 级诊断时另带 `gut_diagnostics`（逐键含义见 contract §4.6）。

| exit | 含义 | 触发 |
|---|---|---|
| `0` | 全部片 `passed`（`ok=true`） | — |
| `1` | 判定失败（`ok=false`，stdout 有 JSON） | 任一测试失败 / 超时 / 拉起失败 / 零测试片（`not_run`）/ 等槽超限（`gate_wait_timeout`，引擎未拉起）/ 空选面 / 选面非法或越界 / 引擎或 GUT 或项目根不可用 / 被 SIGINT 中断 |
| `2` | 用法错（stdout 无 JSON） | `--jobs < 1`、`gqt gut` 不带子命令、缺 `--project-root`、未知旗标 |

每片的状态与原因码在 `summary.shards[].status` / `.reason` 逐片披露；失败明细在 `failures[]`，逐条带片号。测试失败的条目是 `{shard, script, test, detail?}`：`detail` 为有界 400 字的失败明细（`[Failed]:` 断言消息、`at line N`、`Unexpected Errors` 的引擎续行、归属到该测试的引擎 `ERROR:` 首行），没有明细的条目不带该键。

## 诊断透传（error 级）与装载失败

`gqt gut run` 把 **error 级**的诊断原样透传到 `gut_diagnostics`：片级 `summary.shards[].gut_diagnostics[]` 与拍平的 `summary.gut_diagnostics[]`（每条多一个 `shard` 号）两处同形，每条 `{source, level: "error", text, script?}`。没有诊断时两处键都缺席。

- **来源**：GUT 自己的 `[ERROR]:` 行 → `source=GUT`；Godot 引擎的 error 行（`ERROR:` / `SCRIPT ERROR:` / `USER ERROR:` / `USER SCRIPT ERROR:`）及其紧随的 `at: … (res://…:行号)` 位置行 → `source=godot`。级别恒为 `error`，gqt 不改级别、不擅自中断——`ok` 与退出码跟着 GUT 走。
- **不透传的**：GUT 的 `[WARNING]:` / `[INFO]:` 等低于 error 的行；测试结果类的行（`Failed` 等，走 `failures[]`）；GDScript backtrace 的帧行（只留错误原文与位置行）。单行截 400 字；同一片内同一文本只出一条（拍平的 `summary.gut_diagnostics[]` 按片保留，不做跨片去重）。
- **归属规则**：backtrace 帧落在 `res://tests/` 下且函数名以 `test` 开头的引擎 error 块不重复列——测试因此失败的，失败片段已在 `failures[].detail`；测试通过的是被断言为预期的 `push_error`。帧在测试文件里但函数名不以 `test` 开头（装载期 `_init` / `_static_init` / helper），或归属不到任何测试的，必须透传。
- **装载失败**（例如测试脚本有语法错误，SEE-1728 起两通道一致）：坏脚本被剔出执行清单并经 `gut_diagnostics` 点名（`SCRIPT ERROR: Parse Error: …` 与位置行、`ERROR: Failed to load script …`，source=godot——冷通道取自 stderr，常驻通道取自合流的腿日志，常驻片的 stderr 恒为空），其余测试照跑并计数；`ok` 与退出码同「这些脚本从不在选面里」的等价情形。冷通道顺着 GUT 自跳；常驻通道由宿主预检剔出（`shards[].scripts_dropped` 有剔除时披露），挂起守卫保留（`load()` 非 null 但 `can_instantiate()==false` 的包装脚本同样剔出，拦在收集期之前）。该片有其余脚本时其余照跑；整片全被剔除时不参与 `ok` 判定也不产 `failures[]` 条目；整次运行一个测试都没跑才是 `not_run`（`ok=false`、exit 1）。同一选面换通道、换分片数，`ok` / 退出码 / `summary.totals` 一致。
- **宿主致命退出具名（§SPEC-004 / GQT-021，SEE-1728）**：常驻腿宿主未回写响应就退出（预检 `quit(5)`、哈希门、会话致命等）→ 该片 `status=run_error`，`shards[].reason` 与 `failures[].reason` 均为具名 `host_exit_no_response`（detail 为宿主日志尾部），`elapsed_s` 如实（< 等待上限）——不再投影成 `timeout`；真等满上限的腿级超时与冷通道等满 `--timeout` 仍 `timeout`。整次运行零测试（所有片被剔空）时 `failures[]` 逐片带 `no_tests_ran` 条目（R-3 输出自洽）。
- **壳侧失败不进这个键**：分片、槽位等待、引擎拉起、gqt 超时、聚合的失败由 gqt 自己的具名原因走 `failures[]`，两类在输出里可区分。

## 执行模块接口（`gutexec`）

`gqt gut run` 不自己拉引擎，全部经叶包 `src/godot_qa_toolkit/gutexec/`。接口类型在 `gutexec/types.py`。

**三个入口**

| 入口 | 做什么 |
|---|---|
| `run_once(request)` | 冷通道：一次进程跑一批 GUT，结果是权威的。缺省把腿超时映射为 `RunResult(status="timeout", rc=None)`，rc=0 且无 GUT 测试流证据映射为 `not_run` |
| `open_session(workspace, leg_timeout_s=600, env_extra=None, godot_bin=None)` | 在**槽工作区**上开常驻会话，返回 `ResidentSession`（`run(request)` / `close()` / `with`）。真实根上开会话抛 `ResidentSlotRequiredError` |
| `run_legs(workspace, selection, legs, policy=None, equivalence=None, timeout_s=600, env_extra=None, session=None)` | 统一入口：逐腿按能力路由、过等价门，被拒的腿回退冷通道；返回 `LegsResult`（`legs` / `transports` / `gate_events`）。路由与等价门经回调注入（`RoutePolicy` / `EquivalenceGate`），叶包自身无路由语义 |

**`RunRequest`（输入）主要字段**：`project_root`、`timeout_s`、`selection`（`Selection`）、`env_extra`、`pre_run_scripts`（spawn 前调用的插桩钩子）、`extra_argv`、`isolation`（`None` 继承宿主 env；`"fresh"` 为一次性 HOME/XDG/TMPDIR，退出即毁）、`gate_root`、`label`、`workspace`、`raw_gut_args`（原样参数通道，建图腿用）。

**`RunResult`（输出）主要字段**：`status`、`rc`、`tail`、`stdout`、`stderr`、`elapsed_s`、`transport`（`cold` / `resident`）、`source`、`tests_ran` / `pass_count` / `fail_count`、`failing_tests`、`failing_pairs`、`executed_scripts`、`evidence`。
`status` 七态：`passed` / `failed` / `timeout` / `launch_error` / `run_error` / `not_run` / `gate_wait_timeout`（冷片等槽超限：引擎未拉起、`rc=None`、不计通过；上限与各命令的上报形态见 [README.md](README.md)「Wait caps and `gate_wait_timeout`」）。计数只认权威源：冷通道取 GUT Run Summary 的 `Totals` 块，常驻腿取结构化回报；汇总块缺席时三键为 `None`，不用文本猜数。

**`Selection` 与路由规则**：`Selection(tests_glob, scripts, recurse)` 是冷 argv 与常驻请求的共同投影源——两侧要么跑同一集合，要么冷通道具名拒绝（`ColdSelectionUnsupportedError`），不留静默分歧。`run_legs` 的路由：带 `pre_run_scripts` / `extra_argv` / 腿级 `env_extra` / `isolation` 的腿恒冷；`RoutePolicy.allow_resident` 未注入或未放行即冷（fail-closed）；等价门 `before_resident` 拒绝即本腿回退冷。逐格投影（27 格）见 [mutation-architecture.md](../mutation-architecture.md) §13「选面投影」。

`gqt gut run` 自身的路由：只有**一片**且冷通道可表达（full / 显式目录 / `res://tests/` 内且前缀匹配的单脚本）时走冷通道，其余每片各建一个影子槽 + `open_session` 常驻会话。多脚本精确面只有常驻能表达。

## 原子化规则与 lint

`gutexec` 的改动受库自测的静态 lint 门约束（纯 AST/文本扫描，随默认 `pytest tests/` 一起跑）：

```bash
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_atomization_lint_see1658.py \
  tests/unit/test_atomization_lint_rev15_see1658.py \
  tests/unit/test_atomization_lint_s8_see1704.py
```

其中 **S8** 规定 `src/` 内直接拉起 Godot 进程的代码只允许出现在 `gutexec/engine.py`（`spawn_godot` / `run_godot` / `spawn_resident_worker` 三个原语）——新增任何绕过执行层的引擎拉起都会判红并点名文件与行。别处要拉引擎，改成调用这三个原语。规则全表与豁免面见 [testing.md](../testing.md)「静态 lint 门」。

## 运行态门（真实 Godot）

真机组（带 `real_godot` marker 的用例）的正式跑法是运行态门 `tests/ci/isolation_runner.py standalone`：逐条独立进程冷跑，每条配全新 HOME/XDG/TMPDIR，并核对引擎账、模板/克隆 inode 不共享、环境与登记全局零差异、拉起账对账（G6）。`gutexec` 的拉起原语每次拉起都留一条带发起模块的记录，供 G6 对账。完整命令、分片与本机并行跑法见 [testing.md](../testing.md)「运行态门：standalone」。**真机 pytest 全量按 Owner 2026-12-05 口径不本机重跑，以 CI 工件为准。**

## 已知边界

1. **选面判据不读 `suffix`**：脚本枚举只读 `.gutconfig.json` 的 `dirs` / `prefix` / `include_subdirs` 与 `tests.exclude`（与既有 `measurement.classify` 判据一致），文件名后缀不是判据；full 面恒递归。枚举与引擎实际收集的等价性由真机对拍背书，不靠判据单方面断言。
2. **KOL 全脸不是单进程车道**：KingOfLikes 的全脸混了 e2e / performance 等不按单进程设计的车道，不适合直接作 `gut run` 的默认对拍面；对拍锚点取 **unit 面**。要跑全脸须自己确认车道形态。
3. **`executed_scripts` 把 GUT 标 `Risky` 的脚本算作已执行**：`executed_scripts` 是「引擎实际执行的脚本」的权威源，按 GUT 运行流里的脚本头集解析；GUT 标 `[Risky]` 的脚本同样计入（口径说明，与对拍同口径）。
4. **超时片只留很窄的一截输出**（已知限制）：真实超时（等满 `--timeout`）的片，`summary.shards[]` 记录不带任何捕获输出；`failures[]` 里该片条目的 `detail` 只是捕获 tail 的末 400 字。冷通道的 tail 是「运行流 + `--- gqt: stderr ---` + stderr」，常驻片是合流的腿日志；stderr 非空时这 400 字往往只剩 stderr 末尾（例如此前一条引擎错误的 backtrace 帧行），运行流里非 error 级的进度行——哪个测试在挂——因此看不到。超时前打印的 error 级行仍经 `gut_diagnostics` 透传（有则有）。要定位挂死，按该片的脚本在本地复现（隔离 HOME，沿用或放宽 `--timeout`）。

其他已登记观测：常驻无响应腿（宿主退出 / 腿级超时）的 `elapsed_s` 现已如实回填实际等待时长（SEE-1728 工作项 B，原观测「恒 0.0」不复存在）。
