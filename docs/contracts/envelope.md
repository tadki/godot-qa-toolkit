# 公共信封与边界契约

> **CLI 入口**：全部一级入口（`gherkin` / `mutation` / `measure` / `gut` / `doctor`）
>
> **源码入口**：`src/godot_qa_toolkit/cli.py`
>
> 本文定义全命令共用的部分；各域的增量见 [../contract.md](../contract.md) 导航表里的分册。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. 定位与边界

godot-qa-toolkit 是一个**Godot 项目专用的确定性 QA 测试工具插件**（工具链：Gherkin acceptance pipeline、mutation runner、measurement 面〔suite/scope/run/diagnose/map-update/coverage/complexity/arch/parity/registry-diff/risk〕、doctor 自检）。

与 godot-mcp 运行时库的分层边界：

| | godot-mcp（① 运行时库） | godot-qa-toolkit（② 工具库，本库） |
|---|---|---|
| 职责 | 运行时驱动：addon 内核 + node proxy/server + launch/ 控制面（启动/驱动真实 editor） | 测试手段：对任何 Godot 项目做测试度量与判定 |
| 与被测项目关系 | 以运行时身份接入项目（MCP 端口、lease、协议） | 以**离线测试工具**身份消费项目（显式 `--project-root` 或受控向上发现 `project.godot`） |
| Godot/GUT 依赖 | 通过被驱动 editor 运行 | 通过被测项目自带的 `addons/gut/` 跑测试；工具自身零 Godot 依赖 |

解耦红线（本库自我约束）：

- **零项目耦合**：`src/` 不引用任何具体游戏项目。被测项目根可由显式 `--project-root` 指定，或从目标路径/CWD 向上发现最近的 `project.godot`；显式非法或发现失败均 fail-loud。
- **消费方显式可控**：需要消除环境歧义时传 `--project-root`；发现只回答项目根，不推断无关目录或仓库布局。
- 源码不引用任何具体游戏项目，注释用中性表述（`grep -rn KOL src/` = 0）。

## 2. 调用形态

```
gqt <command> [args]           # console script（pyproject [project.scripts]）
python -m godot_qa_toolkit.cli <command> [args]      # 等价入口
```

**五个一级入口**：

```text
gqt
├─ gherkin compile / run / mutate
├─ mutation
├─ measure suite / scope / run / diagnose / map-update / coverage / complexity / arch / parity / registry-diff / risk
├─ gut run
└─ doctor
```

**无兼容层**：不保留别名、argv 重写、隐藏 parser 或弃用警告；不存在的子命令或旗标由 argparse 拒绝（exit `2`，stdout 无 JSON）。stdout `tool` 值为 `gherkin` / `mutation` / `measure.<leaf>` / `gut.run`。版本化标识为 `measurement-suite/3` 与 `measurement-report/3`；attribution 当前 schema 为 `test-attribution/7`；旧 schema 产物一次性失效，无迁移无脏合并。

## 3. 统一输出 JSON 契约

所有子命令在 **stdout** 输出恰好一个 JSON 对象（`ensure_ascii=False`，缩进 2），带换行结尾：

> **doctor 例外**：`gqt doctor` 自检 JSON 打 **stderr**（不产出判据 JSON），stdout 恒空——它与其它子命令不同，不判被测对象而是判定「全局 `gqt` 的 editable 安装源（一个 gqt 检出）与当前所在检出的路径与 HEAD 是否一致」，结果属于诊断而非判据；错配时 exit 2（见本文「退出码」）。

```json
{
  "tool": "<gherkin|mutation|measure.<leaf>|gut.run>",
  "ok": true,
  "summary": { },
  "failures": [ ]
}
```

- `tool`：命令路径（`gherkin` / `mutation` / `measure.<leaf>`，如 `measure.coverage`；一级入口 `gut` 的 `tool` 恒为 `gut.run`，见 [gut-and-doctor.md](gut-and-doctor.md)；`doctor` 例外见上），恒定。
- `ok`：机器判定总结论（P0' 原则——结论确定可判，工具内不做启发式打分）。
- `summary`：各工具专属度量（见各域分册），结构随工具不同。
- `failures`：失败明细数组，`ok=true` 时为 `[]`。每项至少含 `reason` 字符串。**killed verdict 永不进 failures**（含差分复用重建的记录——与常规路径同一过滤，见 [mutation-execution.md](mutation-execution.md) 差分条）。`measure scope` 的三种形态均带本键：成功为 `[]`，失败明细在 `failures[].reason`，与 `summary.error` 同文案。

各工具的额外顶层字段：

| 工具 | 额外字段 | 说明 |
|---|---|---|
| complexity | `config`、`warnings` | 生效阈值 `{warn_complexity, max_complexity}`；仅告警项（不进 failures） |
| mutation | `jobs`、`results`（仅多文件信封）、`stage_timings`、`stage_reconciliation`、`rss_peak_mb`、`disk_delta_bytes`、`knobs` | 见 [mutation-disclosures.md](mutation-disclosures.md)「测量仪表」条；测量字段只加不改。单文件恒为 flat 契约（含显式 `--jobs 1` 与 `--jobs > 1`），信封键投影进 `summary`；`results[]` 只属于多文件编排层；顶层测量字段只在非 dry-run 的正常输出，dry-run 的 `summary.stage_timings` 见该条 |
| gut.run | 无额外顶层字段 | 全部度量在 `summary`：`selection` / `plan` / `concurrency` / `totals` / `shards` / `spawns`，见 [gut-and-doctor.md](gut-and-doctor.md) |

错误兜底：stdout 无 JSON（JSON 解析失败）= 工具实现 bug 或进程级崩溃，消费方按「不可信」处理，而非按 fail。

**运行期失败信封**：判定之外的两类运行期失败——调用方给出的输出路径写不出去、外部 JSON 输入不合法——同样是 exit 1、stdout 恰好一个 JSON、stderr 无 traceback（既有的具名进度行不算）。基础形态只有四键，`failures[0].reason` 与 `summary.error` 同文案；写盘失败的文案带目标路径与原因：

```json
{
  "tool": "<命令>",
  "ok": false,
  "summary": { "error": "<失败点>: <目标路径>: <原因>" },
  "failures": [ { "reason": "<与 summary.error 相同>" } ]
}
```

- 收口方式沿用既有模式：域层抛具名错误，CLI 边界转信封。**不新增吞异常的兜底处理器，也不靠自动建目录把写失败变成成功**；`measure run --out` 与归属产物自动建父目录是既有行为，建目录这一步失败同样具名。先写的产物已落盘、后写的失败时不得出现假 `ok=true`：已落盘的那一件留在盘上，信封点名失败的那一件。退役键与形态不符的输入同样是失败（fail-loud），由信封承载。
- 在基础形态上另带具名键的出口有三处：`measure run` 的域层失败带 `summary.measurement_error: true`，`failures[0].reason = "measurement_error: <文案>"`（[measure-run.md](measure-run.md)）；`gherkin compile --keys` 的私有目录建不出（及其余 `SuiteError`）带 `summary.suite_error: true`，`failures[0].reason = "suite_error: <文案>"`（[gherkin.md](gherkin.md)）；`measure risk --performance-file` 读不出或不是 JSON 时沿用既有富信封，`summary` 另带 `reason` / `reason_detail` / `suggested_action`（[measure-risk.md](measure-risk.md)）。另有两处文案不完全相同：`registry-diff` 的形态拒绝在 `failures[0].reason` 前加稳定前缀 `snapshot format invalid:`（[measure-static.md](measure-static.md)）；`measure scope` 项目根不存在时 `summary` 另带既有的 `project_root` 键（[measure-map.md](measure-map.md)）。
- 逐命令落点：`measure suite --out`（[measure-run.md](measure-run.md)）、`measure parity --report` / `--registry-out`（[measure-static.md](measure-static.md)）、`measure registry-diff` 的输入校验与 `--out`（[measure-static.md](measure-static.md)）、`measure run` 的 `--out` 与三个输出路径的五处触点（[measure-run.md](measure-run.md)）、`measure diagnose --out`（[measure-run.md](measure-run.md)）、`gherkin compile` 的既有 manifest 与私有目录（[gherkin.md](gherkin.md)）、`measure risk --performance-file`（[measure-risk.md](measure-risk.md)）。
- 外部 JSON 输入的校验口径与 recipe 一致：被下游直接消费的全部字段在启动前校验完，任意 JSON 值都是具名结果，不泄漏 `AttributeError` / `TypeError` / `KeyError`。落到两个输入点：`registry-diff` 的快照（[measure-static.md](measure-static.md)）与 `risk --performance-file`（[measure-risk.md](measure-risk.md)）。

## 4. 退出码

| exit | 语义 | 触发 |
|---|---|---|
| 0 | 判定通过（`ok=true`） | 任意子命令 |
| 1 | 判定失败（`ok=false`，stdout 有 JSON） | verdict fail / run_error 中止 / 目标文件或 GUT runner 不存在 / 输出路径写失败 / 外部 JSON 输入非法（后两类见本文「运行期失败信封」）；`gqt gut run` 另含：任一测试失败 / 超时 / 拉起失败 / 零测试片（`not_run`）/ 空选面 / 选面条目非法或越界 / 引擎或 GUT 或项目根不可用 / 被 SIGINT 中断（见 [gut-and-doctor.md](gut-and-doctor.md)）；另含性能预算具名失败 `budget_wait_timeout` / `budget_unavailable`（见本文「性能预算与命令级披露」条） |
| 2 | 用法/装载错误，**stdout 无 JSON** | argparse 参数错误（含 `gqt gut` 不带子命令、`gut run --jobs < 1`、缺 `--project-root`、未知旗标）；`doctor` 的 `mismatch` / `not_installed`（自检 JSON 打 stderr、stdout 恒空） |

约定：exit 2 是「调用方自己错了」，exit 1 是「被测对象判为失败」。消费方自动化只应区分 0 与非 0，并解析 stdout JSON 细分 1 的形态。

## 5. `--project-root` 与边界约定

- `mutation` / `measure` 各测量面：显式 `--project-root` 优先；缺省从目标路径（无目标则 CWD）向上发现最近的 `project.godot`。显式值不存在/非目录、或发现失败均 fail-loud。`gherkin` 仍按各叶子契约显式传根。根目录必须含 `addons/gut/gut_cmdln.gd`。
- **Godot 二进制定位**：三级优先 = `--godot-bin <path>`（命令级覆盖，共九条命令注册：`gherkin run`、`gherkin mutate`、`mutation`、`measure run`、`measure diagnose`、`measure coverage`、`measure risk`、`gut run` 经 `cli.py` 的 `_add_godot_bin_arg` 注册；`measure map-update` 在 `build_parser` 里以 `inc.add_argument("--godot-bin")` 单独注册，供 toolchain probe。`gherkin compile`、`measure suite`、`measure scope`、`measure complexity`、`measure arch`、`measure parity`、`measure registry-diff` 与 `doctor` 不注册该旗标，只能经 `GQT_GODOT_BIN` 或 PATH 解析）> 环境变量 `GQT_GODOT_BIN` > `PATH` 首匹配（均无 → 字面量 `godot`）。显式路径（env 或 flag）不存在/不可读/不可执行 → `BinaryConfigError` → 统一 JSON 错误契约（`ok:false`，消息含来源标签与路径）。**`--path` 形态随二进制类型同源**（`detect_binary_kind()` 判定）：win64 通道 `/mnt/` 绝对路径经 `wslpath -w` 转 Windows 形式（不可转换原样），linux 通道一律原生形态不转换——转换原语单一出处（`gutexec/engine.py` 的 `godot_project_path`），mutation 与 coverage 共用。
- 工具在该 root 下运行 `<godot> --headless --path <root> -s res://addons/gut/gut_cmdln.gd [-gdir=<tests_glob>] -gexit`（`<godot>` 为上述解析结果；`-s` 必须是 res:// 形式，绝对路径会被 Godot 拒绝加载——见 `gutexec/parse.py` 的 `GUT_SCRIPT_RES_PATH` 注释；冷通道入口与完整的选面→argv 投影见 [../architecture/gutexec.md](../architecture/gutexec.md)）。
- 工具可能写入的路径仅限：`measure run` 映射构建的临时插桩目标（finally 恢复；coverage 的行级映射投影不改写目标文件；mutant 只写影子槽内目标，真实仓零写入，见 [mutation-execution.md](mutation-execution.md)「磁盘影子注入」条）、遗留 coverage sink 的显式清理（`--prune-sinks`）、影子槽池 `<root>/.qa-cache/mutation-pool/slots/`（Linux/win64 同机制；池锁不可用时回退项目外 fresh ext4 农场 `gqt-mutation-farm`，XDG/tmp 下、归还即删）、选面物化目录 `<root>/.gqt-attr-select/<id>/`（按脚本集内容哈希命名，在项目根而不在 `.qa-cache/` 下，这样影子槽会携带）、`gqt gut run` 冷分片与 `gqt gherkin run` 在真实项目树临时写入的当前测试标记钩子 `<root>/addons/gqt_test_mark_<run_id>.gd`（运行结束即删，见 [gut-and-doctor.md](gut-and-doctor.md) 第 3 节），以及 `<root>/.qa-cache/` 下的工具自有缓存（gqt-timing 预算锚、gqt-mutation-resume-v2 断点续跑（manifest 索引层 + per-id 条目；file-key 含身份包成分）、**mutation-pool 持久 warm 池**（Linux/win64 同机制；池 schema `see1550-pool/1`：槽位 hardlink COW 影子树 + `.godot` 实拷贝 + 池账本/每槽 flock；槽数上限 8、磁盘预算 `GQT_MUTATION_POOL_BUDGET_MB`（缺省 512）LRU/prune）、gqt-mutation-resume（v1 遗留目录，不读不写不删）、gqt-coverage 行级覆盖事实（含身份包）、gqt-godot-slots 并发闸锁文件、gqt-mutation-progress 运行进度分片（per-worker 分片 + 读侧聚合）、gqt-mutation-cost-priors.json 成本感知四键先验（收尾方单点原子写）、gqt-mutation-file-timing.json 耗时估算的逐文件校准样本（run 收尾写入，持锁文件 `gqt-mutation-file-timing.json.lock` 串行化读改写，写失败只 stderr 告警、不影响判定）、**hang-registry 卡住登记表**（`hang-registry.json` + 文件锁 `hang-registry.lock`，冷热共用、跨进程跨次运行共享）、**host-wait-samples 等待上限样本**（`host-wait-samples.json`，按选面键跨进程累积）、gqt-prewarm 新鲜度证明与项目级锁（proof.json / prewarm.lock / 失效侧写 .stale）——均自含 .gitignore；建槽前置先写 `.qa-cache/.gitignore` 为 `*`，失败 fail-loud），以及**测试地图 `.qa-cache/attribution-map.json` 及其 `.lock`**（项目唯一一份，位置由代码决定，只由地图契约 `refresh` 经唯一 tmp + `os.replace` 原子写入；地图写入路径带自含忽略文件 `.qa-cache/.gitignore`（内容 `*`）：第一次写地图之后该文件存在，创建 / 全量重建腿、`map-update` 增量腿与变异 prepare 自动续新的增量腿三处落点同此；该文件已存在时一律不改写（内容不是 `*` 也原样保留），写失败只吞 OSError、不影响地图写入、不新增失败面——与 `gutexec.workspace.ensure_qa_cache_ignored`（`mutation/shadow.py` 同名转发）的「fail-loud + 内容不符即覆写」有意不同）。归属账本与执行隔离槽同样写在 `<root>/.qa-cache/` 下：账本目录 `.qa-cache/ledger-v1/`（不可变对象 `objects/<key>.json`、指针表 `heads.json` 与锁 `heads.json.lock`、声明文件 `decl_deps.json`）、隔离槽目录 `.qa-cache/gqt-exec-slots/<group>/`（槽树 `slot-<i>` 含槽内 `.qa-cache` 与 `.qa-exec-env`、租约 `slot-<i>.lease`、槽清单 `.manifests/<slot>.json`）与逐身份耗时摘要 `.qa-cache/attr-durations-latest.json`（字段与读写清理规则见 [measure-map.md](measure-map.md) 与 [artifacts-and-cache.md](../architecture/artifacts-and-cache.md)）。项目之外另有一处：运行时语法覆盖层把补丁语法文件写进系统临时目录 `gqt-gd2py-grammar<uid>/gdscript-<哈希>.lark`（按内容寻址、同目录 `tmp` 加 `os.replace` 原子写、不清理；文件缺席时由首个解析 GDScript 的进程在首次解析时写入，已在则只读复用，项目树零写入；见 [ADR-0026](../adr/0026-d003-runtime-grammar-override.md)）。
- **生成类持久写入**：positional `gqt gherkin compile --write` 可写 `<root>/gherkin/ir/` 与 `<root>/gherkin/generated/` 两目录（gitignored 一次性产物；写入 opt-in，`summary.wrote` 逐文件披露；写入前置校验 `<root>/addons/gut/gut_cmdln.gd` 在场）。**清理范围**：默认 clean 只删除能按内容标识确认归属的**顶层**产物——ir 下带 `ops_version` 标识的 JSON、generated 下带 `# generated by gqt gherkin compile` 生成头的文件（`test_*.gd`/`gherkin_worker.gd`）、可解析 manifest；归属看内容不看文件名，带同样标识的调用方顶层文件同样清理并在 `summary.clean.removed` 具名披露，无归属标识的调用方文件与嵌套目录零触碰并在 `summary.clean.kept_unowned` 具名披露；工具自有待运行套件（`.gqt-run-*` 归属标记）保留并在 `summary.clean.kept_owned_suites` 披露（不静默清掉）；完整输出契约见 [gherkin.md](gherkin.md)。**写入原子性**：逐目录可写性探测先行——任一不可写即具名 `ok=false`、上一次产物逐字节不变；写入经临时文件 + `os.replace`，失败按快照回滚；成功后才执行陈旧产物删除。`--keys` 始终写盘：缺省创建 `<root>/gherkin/generated/.gqt-run-<uuid>/{ir,generated}`；显式 `--out-dir` 则写 `<out-dir>/{ir,generated}`，必须位于项目内，非空 caller-owned 目录具名拒绝且绝不清空/删除。**迁移/变异临时面**：batch 变异通道每轮写 `<root>/.qa-cache/gqt-gherkin-mutate-<pid>-<token>/mutant_<n>.json` 临时副本，经环境变量 `GQT_GHERKIN_IR_OVERRIDE` 投喂生成的 GUT 进程（磁盘 IR 全程零改写——被 SIGTERM/SIGKILL 终止不留变异态；**该变量默认剥离、仅 mutate 显式投喂**：`isolated_godot_env()` 从父环境剥离它，普通 `gherkin run` / 私有套件 / validator / measure gherkin 臂不受父环境影响，三件哈希绑定不可被环境变量绕过）；resident worker 另写每轮独立的 `<root>/.qa-cache/gqt-gherkin-worker-<uuid>/`，退出及配置/启动失败均回收。**启动清扫只覆盖 pid 标记的两处**：batch 变异 scratch `gqt-gherkin-mutate-<pid>-<token>` 由同一项目下次 `gherkin mutate` 启动时清扫；Godot 隔离根 `gqt-godot-iso-<pid>-<token>` 由 gherkin 管线下次拉起 Godot 时清扫（`gherkin run` / `mutate` / validator / 私有套件执行，含 measure 的 gherkin 臂），只扫当前进程的系统临时目录。两者都只回收 pid 已死的条目，pid 仍活的并发进程条目不动。`--worker` 通道的 `gqt-gherkin-worker-<uuid>/` 不带 pid 标记、不在清扫范围，被外部终止后会滞留（既有行为）。真实 Godot 的隔离根仅落系统临时目录 `gqt-godot-iso-<pid>-<token>`，进程上下文退出即销毁，不写入交付树或真实用户目录。
- timeout 语义：单次 GUT 全套测试的 wall-clock 上限（`--timeout` 默认 600s；`BUDGET_CAP_S` 同值）；cold 源下被测项目基线超过 timeout 时 mutation 返回 run_error 中止（数据不可信优于慢数据；map 源没有基线运行）。mutation per-mutant 上限自适应 = max(显式 timeout, baseline 实测耗时 × F)（F 可由 `--timeout-factor` 覆盖，默认 2.0；只放大不收紧，`summary.adaptive_timeout_s` 可查；map 源基线快照 elapsed=0，上限即显式 timeout）。全部 godot 子进程（mutation baseline/per-mutant 与 coverage）经跨进程 flock 槽位闸（容量 env `GQT_GLOBAL_GODOT_SLOTS`，缺省 max(2,cpu//2)；等槽时间不计入 timeout；fcntl 缺失平台告警一次后放行不阻塞）。**持槽窗口**：mutation 侧按腿持槽——常驻 worker 会话只在一条腿执行期间占槽（含会话的惰性启动与 boot），空闲让出，放槽前先确保这条腿的引擎已停；mutant 冷腿、canary 冷腿与冷重跑腿锚真实仓根，与常驻会话共用同一项目的名额，同一会话任一时刻至多占 1 槽。`--timeout` 同时是常驻目录面宿主上限的来源（见 [mutation-execution.md](mutation-execution.md)「常驻目录面上限与会话超时同源」条）。
- **引擎进程形态与回收**：gqt 拉起的每个引擎进程一律（a）**独立进程组**（POSIX `start_new_session`；win64 interop 通道引擎本体是 Windows 进程，组回收只覆盖 WSL 侧启动进程）；（b）**超时整组回收**——`TimeoutExpired` 抛出前先按进程组 SIGKILL，异常载荷与 `subprocess.run` 逐位一致；（c）**PR_SET_PDEATHSIG(SIGKILL)**——gqt 进程被杀时引擎随之消亡（句柄在模块导入期预备，preexec 零 import；非 glibc 平台一次性 stderr 披露降级）。等槽等待上限动态推导 `max(60, 4×腿超时)`（env `GQT_GATE_WAIT_TIMEOUT_S` 显式覆盖），超限冷通道具名状态 `gate_wait_timeout`（`rc=null`，evidence 带 `gate_wait_timeout_s` + `gate_wait_source`），**不计通过**；`gqt gherkin mutate --worker` 的常驻引擎经 `engine.spawn_worker_engine` 拉起（同一进程组/PDEATHSIG形态）并执行期间占槽位、等槽有上限。被等槽上限拦下的腿有可区分的具名原因，绝不计通过/killed（mutation 基线/逐 mutant → 具名 run_error；measure 分片问题桶 `capped` → `resource_capped_shards`；gherkin run/mutate → 具名 `GherkinRunError: gate_wait_timeout: …` 落 failures[].reason）。linux 原生 ELF 引擎的组回收与 PDEATHSIG 精确生效；win64 interop 通道如实披露（引擎本体不受 Linux 进程组语义约束）。
- **等待上限**：三处等待均有上限，口径同 `resolve_arm_timeout`（显式 env > 规模推导，来源字段随披露）：**等槽** `GQT_GATE_WAIT_TIMEOUT_S`（推导 `max(60, 4×腿超时)`，超限冷通道具名状态 `gate_wait_timeout`、`rc=null`、evidence 带 `gate_wait_timeout_s` + `gate_wait_source`，不计通过）；**地图锁** `GQT_MAP_LOCK_WAIT_TIMEOUT_S`（同一推导，超限 `MapLockWaitTimeoutError`（MapContractError 子族）→ `ok:false` 具名 JSON，绝不无锁继续）；**续新总时限** `GQT_MAP_RENEW_BUDGET_S` 或 `measure map-update --renew-budget`（推导同一式），`--timeout` 还按同一式推导续新总预算（显式 `--renew-budget` > env `GQT_MAP_RENEW_BUDGET_S` > 推导）。预算在开工前生效：入口已耗尽 → 具名 `MapContractError`（零阶段启动）；否则阶段执行器的 per-leg timeout 钳到剩余预算（`renewal.effective_timeout_s` 披露）；插桩制备是纯 CPU/IO 段，在每开始一个目标文件前检查剩余预算，耗尽即具名 `MapContractError`，不再开始下一文件；其它阶段仍由既有边界与腿超时兜底，**已完成的续新不因超预算翻成失败**（H-2）。三者缺省均为推导值（项目间/同项目前后期规模差异自适应），显式值优先。
- **性能预算与命令级披露**：有负载的命令在执行前先向性能模块 `gutexec/perf` 要一份计划（schema `gqt-perf-plan/1`），按当前可用内存与 CPU 负载得到动态并发上限（结构见 [../architecture/perf.md](../architecture/perf.md)）。默认并发、显式 `--jobs`、`GQT_MUTATION_JOBS_CAP`、`--shard-width` / `--gherkin-shards`（含对应 env）的生效值都不超过该上限；显式 `--jobs 1` 恒为 `1`。**预算等待**：机器余量不足时排队，等待上限 `min(等槽上限, 180s)`，超限 `failures[].reason` 为短码 `budget_wait_timeout`；账本根 `/var/tmp/gqt-perf-<uid>/`（env `GQT_PERF_BUDGET_DIR` 覆盖）不可用时为短码 `budget_unavailable`——两者均 exit `1`、stdout 单 JSON、零 traceback，不降级为无账串行。**披露**：命令级 `summary.perf`（`{schema, plan, actual}`，加法键，既有键含义不变）由 perf 单点登记、`cli_envelope._emit` 单点投影：成功信封且 `summary` 尚无 `perf` 键时追加；程序化直调命令处理器（不经 `cli.main`）不自动投影。`plan.effective.reason` 的取值见各域分册。`mutation --dry-run` 只走预览口径：不排队、不登记租约、不写账本。应急回退 `GQT_PERF_SCHEDULER=legacy_cpu_only` 退回旧 CPU 公式且不参与账本，stderr 告警一次并在 `plan.mode` 披露。

- **`gqt gut run` 的写入边界与槽硬链接语义**：`gut run` 复用影子槽克隆原语（`gutexec.workspace.create_slot`，与 mutation 池同机制）。它可能写入的路径只有：`<root>/.qa-cache/.gitignore`（建槽前置，内容 `*`，已存在且内容不符才覆写）与槽树本身——Linux 槽落系统临时目录 `gqt-mutation-farm/<slug>/gqt-slot-*`，win64 落 `<root>/.qa-cache/mutation-pool/slots/`，每片结束即删。真实项目树其余部分零写入。**冷通道单片（`--jobs 1` 或单脚本/单目录单片）直接在项目根上跑引擎**，与手动 `gut_cmdln` 直跑一致，不经槽；工具自身除当前测试标记的临时钩子文件（`<root>/addons/gqt_test_mark_<run_id>.gd`，运行结束即删，见 [gut-and-doctor.md](gut-and-doctor.md) 第 3 节）外不改写真实仓文件。**槽的硬链接语义**：槽是项目的硬链接 COW 克隆（文件同设备硬链接、`.godot` 整树实拷贝）。**新建文件与删除不穿透**——槽内新建只落在槽、槽内删除只移除槽的目录项；**原地改写一个真实仓已有的文件会穿透**——两处 inode 相同，槽内对既有文件原地截断/写入会改到真实仓同名文件。`gut run` 自身不做这种原地改写，但依赖该克隆的腿若原地改写既有文件即会穿透，使用者须知此边界。

## 6. 契约增量分类（通用约定）

新增契约条目时，在本域分册的「契约增量分类」一节登记一行，按四类归并，并写明是否向后兼容（加法、向后兼容：消费方只解析已声明字段则零破坏）。

| 类别 | 登记对象 |
|---|---|
| **validity**（有效性） | 判定结果的有效性与降级档：不可判定的 mutant、哨兵与可疑标签 |
| **classification**（分类） | 开放枚举的扩展与计数：`kind`、verdict 档位及对应的 summary 计数 |
| **capability**（能力） | 新的命令面、旗标、输出键与执行通道 |
| **comparability**（可比性） | 跨 run、跨臂可比较的推导量（如分支覆盖这类 observational 推导层） |
