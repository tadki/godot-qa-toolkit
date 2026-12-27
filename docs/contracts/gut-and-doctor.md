# gut 与 doctor 契约

> **CLI 入口**：`gqt gut run` / `gqt doctor`
>
> **源码入口**：`cli.py::cmd_gut_run`、`cli.py::cmd_doctor`；实现在 `src/godot_qa_toolkit/gutrun.py` 与 `doctor.py`
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；本文只定义本域的增量。全部分册的导航见 [../contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. `gqt gut run --project-root <root> [--tests DIR_OR_GD ...] [--jobs N] [--timeout S] [--godot-bin <path>]`

一级入口 `gut` 下只有 `run`；`tool` 恒为 `gut.run`，信封仍是四键（`{tool, ok, summary, failures}`）。它是在统一执行入口（叶包 `gutexec`）外包出的「跑 GUT 真机」的命令，默认按脚本分片并行，经 `run_legs` 与 `open_session` 消费执行层。实现见 `gutrun.py`，执行层结构见 [../architecture/gutexec.md](../architecture/gutexec.md)，用法见 [../runbook/gut.md](../runbook/gut.md)。

- **选面（`--tests`）**：可重复、可用逗号分隔；接受 `res://` 路径或项目内文件系统路径，条目须是目录或 `.gd` 脚本。省略 `--tests` = **full 审计面**（`res://tests/` 递归）。面形态 `full` / `dir` / `script` / `scripts` 在 `summary.selection.face` 披露；`summary.selection.tests` 是归一条目，`summary.selection.recursion` 为 full 恒 `true`、显式目录随项目 `.gutconfig.json#include_subdirs`、单脚本/多脚本为 `null`。项目根之外的条目具名拒绝（exit 1，见下）。
- **枚举判据单源**：脚本清单复用既有 GUT 选面判据（`gutexec.face`，自 `measurement.classify` 零行为搬移）——文件名前缀匹配（`.gutconfig.json` 的 `prefix`，缺省 `test_`）、递归规则（full 面恒递归；显式目录随 `include_subdirs`）、`tests.exclude` 排除目录。**不读 `suffix`**（与既有 `measurement.classify` 判据一致）。mock/helper 之类非测试脚本不进面；枚举与引擎实际收集的等价性由真机对拍背书。
- **分片计划**：脚本排序后均衡切 `min(jobs, 脚本数)` 片，每脚本恰好落在一片、并集等于选面；计划在 `summary.plan.shards[]`（`{shard, scripts}`）确定披露。`--jobs` 省略时请求值取 `max(2, cpu//2)`（与并发闸容量同源公式，`summary.plan.jobs_requested` 如实为 `null`）；省略与显式 `--jobs` 的**生效片数**都由性能预算计划给出、不超过动态上限（`plan.jobs_requested` 仍是原始请求值；见 [envelope.md](envelope.md)「性能预算与命令级披露」）；`--jobs 1` 是单片串行，恒为 1；`--jobs < 1` 是用例错（exit 2，stdout 无 JSON）。片数在 `summary.concurrency.shard_count`，闸容量在 `summary.concurrency.gate_capacity`，预算计划在 `summary.perf`。
- **冷/常驻通道路由**：只有**一片**且冷通道可表达该选面（full / 显式目录 / `res://tests/` 内且前缀匹配的单脚本）时走**冷通道**——真实根工作区 + 一次性隔离 `user://`，argv 与原生 `gut_cmdln` 直跑同形（`summary.shards[].channel = "cold"`，对拍锚）。其余每片各建一个影子槽并开常驻会话（`summary.shards[].channel = "resident"`）。多脚本精确面只有常驻能表达，冷通道遇多脚本会具名拒绝；通道与原因逐片披露，不静默换道。
- **执行与隔离**：每片经统一入口 `gutexec.run_legs` 执行（常驻片注入 `open_session` 的会话，冷片一次进程）。冷腿一次性 `HOME` / `XDG_*` / `TMPDIR`；常驻会话自带 per-process `user://` 隔离。引擎并发峰值由跨进程闸钳制，不超过闸容量。片结束（正常、超时、异常、SIGINT/SIGTERM）停引擎并回收槽与一次性目录。
- **`summary` 键**：`selection` / `plan` / `concurrency` / `totals` / `shards` / `spawns` / `gut_diagnostics`（有 error 级诊断时在场，见下）。
  - `totals`：`tests_ran` / `pass_count` / `fail_count` 为逐片权威计数之和；无任何权威源的片缺席，总计相应为 `null`（不猜）。
  - `shards[]`：`shard`、`scripts`、`channel`、`status`、`reason`、`tests_ran`、`pass_count`、`fail_count`、`elapsed_s`、`executed_scripts`（引擎实际执行的脚本，排序）、`pending_count`（常驻测试级字段在场时披露，冷腿缺席）；常驻片另带 `boot_s` 与 `scripts_dropped`（宿主预检剔出的装载不了脚本清单，`res://` 路径排序；无剔除时零键增量）。`status` ∈ `passed` / `failed` / `timeout` / `launch_error` / `not_run` / `run_error` / `gate_wait_timeout`（冷片等槽超限，引擎未拉起、`rc=null`，见 [envelope.md](envelope.md)「等待上限」）；`reason` ∈ `ok` / `tests_failed` / `timeout` / `launch_error` / `no_tests_ran` / `run_error` / `gate_wait_timeout` / `host_exit_no_response`，片内异常转具名原因码（如 `engine_unavailable` / `gut_missing` / `selection_invalid` / `slot_provision_failed` / `cold_selection_unsupported` / `session_boot_failed`）。**装载失败两通道一致**：装载不了的测试脚本（`load()` 为 null 或 `can_instantiate()==false`）被剔出执行清单——常驻通道由宿主预检剔出并在 `scripts_dropped` 点名，冷通道由 GUT 自行跳过；其余脚本照跑并计数，`ok`、退出码与 `summary.totals` 同「这些脚本从不在选面里」的等价情形，同一选面换通道、换分片数三项一致；坏脚本经 `gut_diagnostics`（`source=godot`）点名，不在 `executed_scripts` 里。全剔片不参与 `ok`、不产 `failures[]` 条目，整次运行零测试才 `not_run` fail-close（exit 1）；全剔时逐片在 `failures[]` 给 `{shard, reason: "no_tests_ran"}`。**宿主致命退出具名**：常驻腿宿主未回写响应就退出（预检 `quit(5)`、会话致命等）→ 该片 `status=run_error`，`shards[].reason` 与对应 `failures[].reason` 均为具名 `host_exit_no_response`（`detail` 为宿主日志尾部；腿 evidence 的 `fatal_reason` 同词并携带 rc），`elapsed_s` 如实（小于等待上限）；哈希门失配、位点级编译拒绝与会话致命同归 `run_error`；只有真等满上限的腿级超时与冷通道等满 `--timeout` 的超时仍是 `timeout`。
  - `spawns[]`：`{shard, channel, kind: process|session, elapsed_s}`；常驻片另带 `boot_s`，片内异常时带 `error: <原因码>`。
  - **`gut_diagnostics`（只透传 error 级）**：诊断原样透传——片级 `shards[].gut_diagnostics[]` 与 `summary.gut_diagnostics[]`（拍平带 `shard` 号）两处同形：`{source, level: "error", text, script?}`。**来源与级别**：GUT 的 `[ERROR]:` 行 → `source=GUT`；Godot 引擎 stderr 的 error 行（`ERROR:` / `SCRIPT ERROR:` / `USER ERROR:` / `USER SCRIPT ERROR:`）→ `source=godot`；级别恒为 `error`（gqt 不改级别）。**只留原文与位置**：错误行及其紧随的 `at: … (res://…:行号)` 位置行透传（ANSI 剥除、原文保留、单行截 400 字、text 去重）；GDScript backtrace 的帧行不逐条透传。**归属规则**：backtrace 帧落在测试面（`res://tests/`）**且函数名以 `test` 开头**的引擎 error 块才算归属到该测试、不重复列——测试因此失败的，引擎片段放进 `failures[].detail`；测试通过的是被断言为预期的 push_error。帧在测试文件里但函数名不以 `test` 开头（装载期 `_init` / `_static_init` / helper），或归属不到任何测试的，必须透传——一次全绿的跑不会列出预期错误，但装载测试脚本时的引擎错误不会被静默丢掉。**低于 error 的 GUT 标签（`[WARNING]:` / `[INFO]:`）暂不透传**；测试结果类行（`Failed` 等）走 `failures[]` 不进诊断；其余 GUT 标签（DEPRECATED/ExpectedError/Orphans/Risky/Pending/DEBUG）本轮不纳入。`ok` 与退出码跟着 GUT 走；装载失败的测试脚本在两种通道下结果一致（被剔出执行清单并经本键点名，其余照跑，`ok` / 退出码 / `summary.totals` 同等价情形，详见 `shards[]` 条）。两通道下 Godot 的 Parse Error 原话均经 `gut_diagnostics`（source=godot）透传——冷通道取自 stderr，常驻通道从合流腿日志提取，同一组原文按两种通道形态各喂一遍条目集合一致。无诊断时键整体缺席（零键增量）。**壳侧失败不进此键**：分片/槽位等待/引擎拉起/gqt 超时/聚合的失败由 gqt 具名 reason 走 `failures[]`，两类诊断在输出里可区分。
- **`failures[]` 形态**：`ok=true` 时 `[]`。`failed` 片逐条带片号 + 脚本 + 用例名（`{shard, script, test, detail?}`；`detail` 为有界 400 字的失败明细，口径见本文「失败明细」条，无明细的条目零键增量）；运行流的通配归属（`*`）在具体脚本归属在场时让位，同名去重；无任何归属时回退 `{shard, reason: "tests_failed"}`。`timeout` / `launch_error` / `not_run` / `run_error` / `gate_wait_timeout` 片给 `{shard, reason, detail?}`（`detail` 为捕获 tail 的末 400 字——超时片的可观测限制见 [../runbook/gut.md](../runbook/gut.md)「已知边界」）。片内异常给 `{shard, reason: <原因码>, detail}`。
- **冷通道拉起失败归因**：冷通道片 `rc≠0` 且输出无 GUT 运行证据（`* test_…` / `[Passed|Failed|Pending|Risky]`，即 `gutexec/parse.py` 的 `_GUT_RUN_EVIDENCE` 判据）时 `status="launch_error"`、`reason="launch_error"`——二进制无法启动、立即非零退出、wrapper 失败与加载失败同归此态。**判定边界**：判定面 = 引擎失败 marker 集（`attempt to open script` / `file not found` / `failed loading resource` / `error: failed to load script`，`_GODOT_LAUNCH_ERROR_MARKERS`）**或**「无任何运行流证据」——两者任一命中且无运行流证据即 `launch_error`；marker 集只是诊断面引用（coverage 侧保留），不是必要条件。**有运行证据的真实测试失败**（`_GUT_RUN_EVIDENCE` 命中）维持 `status="failed"` / `reason="tests_failed"`，绝不因输出含 marker 被升格。多分片时同词落到 `shards[].status` 与 `failures[].reason`。
- **退出码**：全部片 `passed` → 0。任一测试失败 / 超时 / 拉起失败 / 零测试片（`not_run`）/ 等槽超限（`gate_wait_timeout`）/ 引擎或 GUT 或项目根不可用 / 空选面 / 选面条目非法或越界 / 被 SIGINT 中断 → 1（具名 JSON，零 traceback）。用法错（`--jobs` < 1、`gqt gut` 不带子命令、未知旗标、缺 `--project-root`）→ 2（stdout 无 JSON）。引擎原始输出不进 stdout。
- **不污染**：每条腿跑在隔离 `user://` 下，真实用户目录零写入；真实项目树只在 [envelope.md](envelope.md)「写入边界」所列路径内写入（影子槽）。冷腿直接在项目根上跑引擎与手动 `gut_cmdln` 一致；冷腿另在真实项目树的 `addons/` 下临时写一个当前测试标记钩子文件，运行结束即删（见第 3 节）；槽的硬链接语义见 [envelope.md](envelope.md)「`gqt gut run` 的写入边界与槽硬链接语义」。

- **失败明细**：`gqt gut run` 的 `failures[]` 每条失败测试条目带 `detail`（**有界 400 字**）——断言消息（`[Failed]:` + `at line N`）、`Unexpected Errors` 的引擎续行（`[N] <engine…>`）、backtrace 首帧归属到该测试名的引擎 `ERROR:` 块首行（引擎 stderr 段先截 200 字，整体再截 400 字）。`gqt gherkin run` 的 `failures[].detail` = 首条断言消息，引擎 stderr 有归属片段时追加 ` || engine: <片段>`（**拼接后整体截 400 字**，断言消息在前、引擎片段在后；`reason` 同时嵌入该 detail）。无明细的条目零键增量，成功路径零变化。

## 2. `gqt doctor`

- 用途：自检「全局 `gqt` 的 editable 安装源（一个 gqt 检出）与当前所在检出的路径与 HEAD 是否一致」，供消费方在切换检出、发版或重排后核对实际运行的是哪份代码。
- 判定对象是**安装一致性**（诊断），非被测项目的判据——因此自检 JSON 打 **stderr**、stdout 恒空，与 [envelope.md](envelope.md)「各子命令 stdout 恰好一个 JSON」的判据通道分叉（例外理由见该文「doctor 例外」）。
- 两个输入：`editable_location` 取自 `pip show godot-qa-toolkit` 的 `Editable project location`（本机 editable 安装源；非 editable 安装时取不到）；`toolkit_root` 的解析顺序 = 显式 `GQT_TOOLKIT_ROOT` → 从 cwd 向上找最近的 gqt 检出根（`pyproject.toml` + `src/godot_qa_toolkit`）。环境变量被显式设置时，两类误用先具名、再比对，均不回退到 cwd 向上探测；`.dev/qa-toolkit` 布局也可识别，不因缺少该布局而误报 skipped；直接在某个 gqt 检出内运行是合法自检场景。
- `gitlink_head` 语义 = **工具树当前 HEAD**（`toolkit_root` 的 `git rev-parse HEAD`；**字段名与输出键不改**；仅 `ok` / `ok_multi_checkout` / `mismatch` 在场）。
- 输出：stderr 一个 JSON，按状态分键：
  - `ok`：`{status, toolkit_root, gitlink_head}`——editable 路径 == toolkit_root。exit 0。
  - `ok_multi_checkout`：`{status, editable_location, toolkit_root, gitlink_head, note}`——editable 指向另一 gqt 检出但两者 HEAD 相同（合法多检出形态，`note` 写明无需动作）。exit 0。
  - `mismatch`：`{status, editable_location, toolkit_root, installed_head, gitlink_head, fix_hint}`——editable 路径与 toolkit_root 不同且 HEAD 不同（或取不到），另在 stderr 打 `gqt doctor: install mismatch (mismatch)`。exit 2。
  - `not_installed`：`{status, toolkit_root, fix_hint}`——检出根已解析但没有 editable 安装（未安装，或是按 tag pip 安装的非 editable 形态），另在 stderr 打 `gqt doctor: install mismatch (not_installed)`。exit 2。
  - `toolkit_root_not_gqt_checkout`：`{status, toolkit_root, reason, fix_hint}`——`GQT_TOOLKIT_ROOT` 指向已存在但非 gqt 检出的目录；不从该目录取 `gitlink_head`，`fix_hint` 指向纠正环境变量而非重装。另在 stderr 打 `gqt doctor: GQT_TOOLKIT_ROOT points to a directory that is not a gqt checkout (toolkit_root_not_gqt_checkout)`。exit 2。
  - `skipped`：无 editable 安装且未解析到工具库根时为 `{status, reason}`；cwd 不在任何工具树内（独立全局使用是合法形态）时为 `{status, reason, fix_hint}`，修复提示 = 在 gqt 检出根运行，或设 `GQT_TOOLKIT_ROOT=<gqt 检出根>` 后重跑；`GQT_TOOLKIT_ROOT` 指向不存在的路径或非目录时同样为 `{status, reason, fix_hint}`，`reason` 具名环境变量与它指向的路径，`fix_hint` 提示改指已有 gqt 检出根或取消该变量。三者均 exit 0，不回退到 cwd 探测。
- exit：一致 / 多检出 / skipped → 0；`mismatch`、`not_installed` 与 `toolkit_root_not_gqt_checkout` → **exit 2**，stdout 无 JSON（[envelope.md](envelope.md) 退出码表的「调用方/环境错」档，不判被测对象）。
- **什么时候重跑 `scripts/install.sh`**：
  1. 要把 editable 安装源换到另一个检出（含首次安装）：在**你要用的那个检出根**跑一次——它把 `pip install -e` 指到该树，并在 PEP 668 externally-managed 环境自动重试 `--break-system-packages`。
  2. 要刷新**打包元数据**时：发版 / 版本号变更、依赖声明或 `[project.scripts]` 入口点变化之后——editable 安装的源码随树即时生效（`import` 直接读树），但 `pip show` 的版本与 `importlib.metadata.version("godot-qa-toolkit")` 要到重装后才更新——`measurement/toolchain.py::inject_toolchain` 注入 recipe 的 `toolchain.gqt_version` 读的就是这个元数据，元数据滞后时它报的仍是安装时的版本。
  3. **不需要重跑**的情况：同一检出里 HEAD 普通前进（提交、pull、rebase 合并、repo-sync 把远端 master 同步进主检出）——editable 安装读的就是当前树的源码，`gitlink_head` 只是该树 HEAD 的记录，HEAD 变化本身不要求重装。
- 错配处置：仅 `mismatch` / `not_installed` 按 `fix_hint` 在目标检出根重跑 `scripts/install.sh`，不要手改 site-packages；`toolkit_root_not_gqt_checkout` 与环境变量路径失效的 `skipped` 先纠正或取消 `GQT_TOOLKIT_ROOT`，不重装，也不回退到 cwd 探测。

## 3. 「当前测试」标记（`gqt gut run` 与 `gqt gherkin run` 的非插桩运行）

- **开启面**：`gqt gut run` 的冷分片与常驻分片、`gqt gherkin run` 与其 `--suite-dir` 目录运行默认带标记，没有开关旗标（`--help` 不列）。mutation、`gherkin mutate`、validator 预检与 measurement 对照腿不带，argv 与请求文件逐字节不变。信封与 `summary` 键集不因标记变化。
- **读法（三键 meta）**：`Engine.get_meta("gqt_cov_slot")` 只在测试体内大于 0，此时 `Engine.get_meta("gqt_cov_ctx_registry")[slot-1]` 是 `"test\t<脚本 res 路径>::<测试名>"`；`before_all` / `after_all`、测试之间、脚本之间 `gqt_cov_slot` 为 0。`gqt_cov_phase` 同窗（体内 1、体外 0），只作维护、不是契约。键名与归属钩子相同，归属钩子不改。
- **冷通道与 gherkin 入口**：在真实项目根写钩子文件 `res://addons/gqt_test_mark_<run_id>.gd`（`<run_id>` 每次运行新生成），经 argv 键 `-gpre_run_script=<该 res 路径>` 交给 GUT；该键插在第一个 `-gexit` 之前，没有 `-gexit` 则追加在末尾。钩子连 GUT 9.6 的五个信号：`start_script`、`start_test`、`end_test`、`end_script`、`end_run`。
- **常驻通道**：不写钩子文件；宿主按请求键 `"mark_current_test": true` 直连同一组信号，读法同上。
- **写入边界与清理**：项目树内只有上述钩子文件；并发两次运行各写各的唯一文件名。运行结束（含超时与异常退出）删除本运行的钩子文件与同名 `.uid` 边车，只删自己创建的文件。
- **与账本的关系**：标记不进记录 key、不进环境子键；账本侧接口见 [ledger-interface.md](ledger-interface.md)。
