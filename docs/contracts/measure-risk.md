# measure 契约：risk

> **CLI 入口**：`gqt measure risk`
>
> **源码入口**：`cli.py::cmd_measure_risk`；实现在 `src/godot_qa_toolkit/risk/`（`shadow.py`、`map_measure.py`）
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；本文只定义本域的增量。全部分册的导航见 [../contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. `gqt measure risk --performance-file <path>` 输入校验

`--performance-file` 接受一份 JSON 文档，来源是上一份 **`measure risk`** 报告的 `performance` 块；被消费的是可选的 `complexity` / `coverage` / `gherkin_cost` 三类字段。校验口径同 [envelope.md](envelope.md)「运行期失败信封」：被下游直接消费的全部字段在读入之后、map 预热与任何测量车道之前校验完（带不带 `--skip-measure` 都一样），任意 JSON 值都是具名结果。不合法即 exit 1、stdout 恰好一个 `ok=false` JSON、stderr 无 traceback，报告文件不写：

| 输入 | 失败信封 |
|---|---|
| 文件读不出或不是 JSON | 沿用既有富信封：`summary.error = performance file not usable: <路径>`，另带 `summary.reason = performance_file_unparseable`、`summary.reason_detail = <异常>: <原因>` 与 `summary.suggested_action`；`failures[0].reason = performance_file_unparseable: <异常>: <原因>` |
| 顶层不是 JSON 对象 | 基础信封：``performance input must be a JSON object — pass the `performance` block of a prior `measure risk` report (got <类型>)`` |
| 含退役键 `acceptance_cost` | 基础信封：``performance input key 'acceptance_cost' is retired — shadow/2 consumes 'gherkin_cost' (fail-loud: the retired key is never dropped silently)``；退役键不会被静默丢弃 |
| `complexity` 在场但不是对象（含 `null`） | 基础信封：`performance input 'complexity' must be a JSON object (got <类型>) — …` |
| `coverage` 在场但不是数组（含 `null`） | 基础信封：`performance input 'coverage' must be a JSON array of objects (got <类型>) — …` |
| `coverage` 的某一行不是对象 | 基础信封：`performance input 'coverage[<i>]' is not a JSON object (got <类型>)` |
| `complexity` 或 `coverage` 行里的 `baseline_median_s` / `head_median_s` 在场但不是数字（布尔不算数字） | 基础信封：`performance input <位置>.<字段> must be a number (got <类型>) — …`，`<位置>` 为 `complexity` 或 `coverage[<i>]` |
| `gherkin_cost` 在场、非 `null` 且不是对象 | 基础信封：`performance input 'gherkin_cost' must be a JSON object (got <类型>) — …` |

`— …` 之后是给调用方的指引文案。按产出形态放行的取值：`complexity` / `coverage` 缺席，或其中数值叶子字段为 `null`、缺失（按 `0.0` 消费）；`gherkin_cost` 为 `null`（按缺席消费）。`risk` 报告自身写出的 `performance` 块里 `complexity` 恒为对象、`coverage` 恒为数组，这两键取 `null` 因此按形态不符拒绝。合法输入的成功输出只含摘要信封（`summary.report` 指向落盘的 `shadow/2` 报告）；`--report` 写不出去为既有具名失败 `report write failed: <路径>: <原因>`（exit 1）。

## 2. `gqt measure risk` 资格、披露与地图宇宙预检

- **negatives 披露**：不可评分文件在报告 `negatives[]` 中带 `eligible=false`、非空 `gap_lane` 与非空 `reason`。属性 setter / getter 形态、纯数据类、纯信号类与 lambda / inner-class 形态一样只给出车道与原因，不转为可评分文件；**被消毒改名的函数名或类声明名**（`gap_lane="sanitized_ir_projection"`）同属此列——局部变量改名（如 `var from = …`）不影响资格，文件照常可评分，消毒面见 [measure-static.md](measure-static.md)「解析面与消毒面」一节；gd2py 转换或转换产物校验失败归 `gap_lane="convert_error"`，`reason` 以 `convert_error:` 开头并指向 GDScript 文件路径/阶段/行号与可行动原因（与 complexity/parity 同分类，不误作读取失败）；形态识别都不命中时兜底仍保证两字段非空。
- **`--core-tests` 路径校验**：非 `--skip-measure` 时生效的 `--core-tests`（显式值或默认 `res://tests/unit/`）必须解析到存在的目录（`res://` 与相对路径按项目根解析）；否则在 map/车道/warm-up 之前具名失败：exit 1、stdout 单 JSON、`summary.error == failures[0].reason` 含该路径与 `--core-tests` 修正提示，不写 `--report`、不产出零覆盖诊断。与 mutation 的显式 res:// `--tests` glob 不存在时的 plan error 级 `tests_glob_target_missing`（[mutation.md](mutation.md)「输入前置校验」，plan_blocked 附锚定路径、先于任何 GUT）同口径对齐：两者都是「面目录不存在 = 配置错误具名失败」，位置分别在 risk 入口与 mutation plan 门。`--skip-measure` 不测量故不校验；`--full-tests` 的同类面不做这项校验。合法空覆盖目录（存在但未覆盖目标）行为不变，`coverage_diagnostic[].unit_covered_lines == 0`。
- **测量模式无合格文件**：触发条件是测量模式下 `eligible_files == 0` 且 `negative_files > 0`（不是 `scored == 0`）。此时 `ok=false`、exit 1，`summary.reason="no_eligible_files"`，并带 `error` / `report` / `eligible_files` / `negative_files` 等诊断键；shadow 报告仍落盘，stderr 同步 `measure risk: no eligible files in measurement mode …`。`--skip-measure` 静态干跑只披露、不改退出码；`eligible_files > 0` 或 `negative_files == 0` 时本分支不生效。
- **地图宇宙外目标预检**：测量模式下在地图就绪之后、任何车道与 warm-up 之前预检；`--skip-measure` 与 `GQT_ATTRIBUTION_MAP_MODE=off` 不走该预检。任一目标越界即整条命令在起 GUT 前具名失败：`ok=false`、exit 1，`summary.reason="target_not_in_map_universe"`，`summary.error`、`reason_detail`、`suggested_action`、`targets_outside_universe` 列出全部越界文件，stderr 同步同一原因；非生产越界目标另带 `targets_non_production`。生产目标给 `gqt measure map-update` 重建指引；全部越界目标都是非生产文件时，指引为传生产 `.gd` 目标。失败时不写 `--report`。
- **生产范围边界**：宇宙 = 范围规则判定的生产 `.gd`（见 [measure-map.md](measure-map.md)）。项目的 Gherkin 验收适配层——`addons/gqt_gherkin/` 下的 harness、validator 等 `.gd`——是验收规格与测试适配代码，不是生产代码：无 `.gqt-scope.json` 时由通用默认排除（见 [measure-map.md](measure-map.md) 范围规则条），有规则文件时随 `production.include` / `exclude` 而定，未被列为生产即同此处理。因此这类文件**不属于生产 CRAP 的测量对象**：作为目标传入即在起 GUT、插桩与 warm-up 之前被本预检拒绝，`summary.targets_non_production` 具名列出，不出分、不写报告。`--intolerant-tests`（见 [mutation.md](mutation.md) 与 [measure-run.md](measure-run.md)）处理的是**测试身份**的插桩失败门控与覆盖盲点披露，不是源文件范围排除机制；`measure risk` 不带该旗标，也不能借它绕过本门。
- **地图形态**：`attrmap.map_source.load_map` 对顶层不是 JSON 对象的地图具名拒绝（`SelectionError`），不出裸 `AttributeError`。risk / coverage 对不可装载地图沿既有 O-1 具名原子重建路径（stderr 披露；只有重建成功才是 rc=0），mutation 在续新关闭时给具名失败信封、exit 1；共同要求是 stdout 单个 JSON、零 traceback。

## 3. 单次装载与出分口径

- **measure risk 单次装载**：`measure risk` 动态面自单次装载闭包出覆盖——B07b 起数据源为账本统一公开接口（`ledger_entry.freshness_state` + `target_universe` + `file_probe_coverage_batch` 一次批量装载全部宇宙目标的 GUT 行事实、可插桩面与 `face_dirs`；臂执行证据取 `execution_evidence`），同账本上目标数增长时装载次数恒为 1，逐文件查询零二次装载；**不读 `attribution-map.json`、无 `map_fp_for_doc` 旧指纹校验门**（新鲜/过期改判账本 `freshness_state` 与批量包 `stale`，臂无效经包内 `execution.arms_valid` 具名拒绝）。**出分口径与 `measure run` 一致：GUT 臂与 Gherkin 臂行事实（各与可执行行取交）由 `coverage/union.py::union_file` 判定并集（复用既有实现，不另写一套），臂无效/缺席（disabled 占位臂）→ 车道结果 `summary.error` 为具名 `union_invalid: arm_invalid:<臂>:<原因>`，不出分**。**具名原因落到报告消费面**：车道层的具名原因（`union_invalid: …`、投影被拒的 `projection_failed: …`（如 `attribution map arms invalid`）、地图不可读的 `attribution map unavailable`）随该文件在 `unknown.reasons[]` 条目以 `detail` 键原样披露（`{file, reason: "run_error", count, detail}`；车道未产具名 error 时零键增量）；records 仍是 `score_status="run_error"`（`covered` / `total` / `coverage` / `score` 皆 `null`）；`coverage_caliber.invalid_semantics` 文案与 records 的实际字样一致；出分车道未产出并集时该文件的 `coverage_diagnostic` 行里 GUT 臂 / Gherkin 臂 / 并集三组为 0、`union_wall_s` 为 `null`，是「未算出」而不是零覆盖；`--full-tests` 非默认值时并集的 GUT 臂按给定目录取面（不回落全量臂），Gherkin 臂无 GUT 目录维度、恒整臂参与。**每文件恰好两次查询**：unit 面（`--core-tests`，默认 `res://tests/unit/`）诊断 + score 并集。**P6 披露**：逐文件 summary 带 `stale`（覆盖该文件的记录任一过期）与 `expired_tests`（过期测试身份），存在过期未补记录不得静默当完整覆盖，完全无未过期记录按既有无覆盖语义处理。**并集判定的身份替身**（只是让 `union_file` 的两道身份检查在本路径可判定，**不承载跨 run 的身份校验**）：账本不存 `run_uuid` 与 probe manifest 摘要，闭包给 `run_uuid` 的是「臂名 + 文件 + 行事实」的摘要（两臂臂名不同，故同账本两臂必异），给 `probe_manifest_sha256` 的是账本级 `instrumentable_lines` 全表摘要、给 `recipe_hash` 兼容键的是账本摘要（P10：如实非 `recipe_hash_pristine` 语义，不用于判新鲜），`target_sha256` 取批量包值（优先记录 `input_files`，无记录回落目标当前盘上 sha）。替身只依赖行事实与 `instrumentable_lines`：它不等价于 `measure run` 的 `probe_manifest_mismatch`（那里要求两臂出自同一次插桩），证明不了两臂出自同一次测量——两臂取自同一份账本由单次装载本身保证。

- **lambda 车道连坐披露**：`measure risk` 报告的每条 negatives 行带 `affected_functions`（整文件没出分的函数数）与 `lambda_host_functions`（其中 lambda 宿主数）；无 gap 文件时零键增量。
