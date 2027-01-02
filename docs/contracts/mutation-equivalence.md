# mutation 契约：等价账本与逐位点判定

> **CLI 入口**：`gqt mutation`（入口见 [mutation.md](mutation.md)）
>
> **源码入口**：`src/godot_qa_toolkit/mutation/`（`equivalent.py`、`sitegate.py`、`diffengine.py`）
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；本文只定义本域的增量。全部分册的导航见 [../contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. 等价账本的询问与总开关

- **询问入口唯一**：`equivalent.query_file`，在位点生成并标定 stable id 之后、排运行计划之前，每个文件每次运行恰一次（串行在 `runner._core_setup`，并发父层在 `planning._plan_diff_phase`）。算子生成、差分复用与报告都不判等价。等价位点不执行，不计入 `mutants` / `killed` / `survived` / `kill_rate`，覆盖前置过滤与预算都不经手它们。
- **判定的施加位置**：`sitegate.decide` 按固定顺序先施加等价（不可变异在扫描期判定，先于本函数），命中的位点记触发器 `equivalent(<label>)` 并离开执行面。`--mutate-all` 只关差分复用，账本照常施加。
- **总开关**：环境变量 `GQT_MUTATION_EQUIVALENCE`，没有对应的 CLI 旗标。未设或取 `1` / `true` / `yes` / `on` 为开；`0` / `false` / `no` 为关，系统条目与项目条目一起关（审计通道），关闭时不读项目账本；其它取值在 stderr 披露一次 `env GQT_MUTATION_EQUIVALENCE=<value> is not a recognized value (0|false|no off; 1|true|yes|on on) — treating as default (on)`，并按开处理。`GQT_MUTATION_EQUIV_PRUNE` 不被读取。

## 2. 系统条目

随 gqt 发布（`equivalent.SYSTEM_ENTRIES`），项目只读。九条的 `category` 都是 `language_semantics`，`source` 为 `system`，`registered_by` 为 `gqt`，`review_status` 为 `accepted`。按操作数的静态类型匹配；判不出类型的一律不剪，照旧生成全部变体。

| 条目 id | 匹配的位点 | 生效条件 |
|---|---|---|
| `EQ_AOR_STRING_CONCAT` | AOR 的 `+`，变体 `-` / `*` / `/` | 任一侧是字符串字面量，或静态类型解析为 `String` 的表达式 |
| `EQ_AOR_FORMAT_PERCENT` | AOR 的 `%`，变体 `+` / `-` / `*` | 左操作数是字符串字面量 |
| `EQ_ARITH_ZERO_ADD` | AOR 的 `+`，变体 `-` | 两侧都是整数字面量，右侧为 `0` |
| `EQ_ARITH_ZERO_SUB` | AOR 的 `-`，变体 `+` | 两侧都是整数字面量，右侧为 `0` |
| `EQ_ARMSWAP_SYMMETRIC` | TERNARY 的 `arm_swap` | 两臂文本相同 |
| `EQ_ROR_NULL_ORDER` | ROR 的 `==` / `!=` 的有序变体 | 任一侧是 `null` |
| `EQ_ROR_STRINGNAME_ORDER` | 同上 | 任一侧是 StringName 字面量，或静态类型解析为 `StringName` 的表达式（变量、参数、属性、`Array[StringName]` 的元素） |
| `EQ_ROR_OBJECT_ORDER` | 同上 | 任一侧的静态类型证明是 Object 派生类：引擎 Object 派生内置类，或 `class_name` 登记的项目类；内置值类型与枚举不剪 |
| `EQ_EMPTY_STRING_ORDER` | ROR 的 `==` → `<=`、`!=` → `>` | 一侧是空串字面量，另一侧是字符串字面量或静态类型解析为 `String`；`==` → `>=` 与 `!=` → `<` 仍生成 |

「字符串字面量」含初始化器恰为 `""` 或 `''` 的 `const` 标识符（`gdstatic.is_static_empty_string`）；同名的任何其它声明（`var`、参数、`for` 变量、非空 `const`）存在时按判不出类型处理。ROR 的有序变体按 null 序、StringName 序、Object 派生序、空串序依次匹配，先命中者定条目。

## 3. 项目账本：`.gqt-equivalents.json`

- **路径与读写**：`<project_root>/.gqt-equivalents.json`（`equivalent.PROJECT_LEDGER_NAME`），位置固定；文件可以没有，没有即空账本。gqt 只读，不改写、不迁移。
- **顶层形状**：JSON 对象，`schema` 恒为 `gqt-equivalents/1`（`equivalent.PROJECT_LEDGER_SCHEMA`），`entries` 是条目数组。
- **条目必填字段**：

| 字段 | 类型 | 约束 |
|---|---|---|
| `match` | 对象 | 位点定位键，见下 |
| `category` | 字符串 | `language_semantics` / `value_range` / `data_convention` / `static_undecidable` |
| `reason` | 非空字符串 | 登记理由 |
| `premise` | 非空字符串 | 前提与失效条件 |
| `guard_tests` | 数组，元素为非空字符串 | 守护测试，每项写 `脚本路径::测试名`（`res://` 全路径或项目内相对路径均可）；`data_convention` 类必须非空 |
| `registered_by` | 非空字符串 | 登记人 |
| `date` | 非空字符串 | 登记日期 |
| `review_status` | 字符串 | `pending` / `accepted` / `rejected` |

- **`match` 的键**：必填九键 `file`、`scope_id`、`scope_hash`、`line`、`column`、`kind`、`operator`、`original`、`mutated`（`equivalent._MATCH_FIELDS`）；可选键 `site_index`（整数，stable id 里 scope 内从 1 起的序号）。`match.file` 写项目内相对路径、绝对路径或 `res://` 形态都可以，比较时去首尾空白并 casefold。
- **其它键**：上表必填字段与 `match` 的必填键之外，条目顶层的其它键（如登记备注）不做校验、不参与匹配、不进报告键；`match` 对象整体回显进报告。
- **登记桩**：`summary.registration_stubs[]` 的每一项就是一条现成的 `match`（`file` 为项目内相对路径），见第 6 节。

## 4. 项目条目的评估与生效

- **评估范围**：`match.file` 是本文件的条目才参与本文件这一轮的评估；别的文件的条目不出现在本文件的任何报告键里。
- **生效判定**（`equivalent._project_effectiveness`），自上而下，先命中者定未生效原因 `why`：

| 顺序 | 条件 | 结果 |
|---|---|---|
| 1 | `review_status` 为 `rejected` | 未生效，`review_status_rejected`；`pending` 与 `accepted` 继续 |
| 2 | 位点定位失败 | 未生效，`site_not_found`。带 `site_index`：`scope_id` 相等、`site_index` 等于位点的 scope 内序号、`column` / `kind` / `operator` / `original` / `mutated` 五项全等，`line` 不参与。不带 `site_index`：`line` 相等且五项全等，之后仍要求 `scope_id` 相等 |
| 3 | 当前 `scope_hash` 不等于登记的 | 未生效，`function_changed` |
| 4 | `data_convention` 类的守护判定不过 | 未生效，`guard_test_red` / `guard_test_missing` / `guard_test_unverified`，见第 5 节 |
| 5 | 全部通过 | 生效 |

- **生效的条目**：位点不执行，`site_decisions` 里记 `equivalent(project:<label>)`，条目带 `stable_id` 进 `summary.equivalent_registered`。**未生效的条目**：位点照常进入后续判定，条目带 `why` 进 `summary.equivalent_ineffective`。
- **行号位移**：带 `site_index` 的条目不因插行、删行失效。同 scope 内新增位点使序号后移时，按不能证明是同一位点处理（`site_not_found`），不把别的位点当成登记过的那个。不带 `site_index` 的条目按 `line` 定位，行号变了即 `site_not_found`。
- 位点签名比较的实现只有一处：`ops.site_fields_equal`，差分复用与账本匹配都调它，键由调用方给。差分复用的内容签名不含 `operator`，见 [mutation-execution.md](mutation-execution.md)。

## 5. 守护判定表

- **适用范围**：只对 `data_convention` 类生效；其它类别不设防。
- **判定面**（`equivalent.GuardVerdicts`）：身份集 = 账本判定记录全集（`ledger_entry.verdict_facts()["identities"]`，跳过 `gherkin://` 开头的身份；含跑过且绿但无归属行的守护测试），红集 = 同一事实的账本判定红对（`red_pairs` / `reds`）。不再从旧 map 文档 `arms.gut_full.test_to_files` 或 `test_verdicts` 取身份，也不经 `verdict_source.map_baseline_snapshots` 读旧快照。`res://` 全路径与项目内相对路径两种写法归一后入集。
- **取表条件**（`equivalent._fresh_verdict_table`）：判定基线来源为 `map`（`verdict_source.baseline_source()` 单源兼容字面量，P18 语义已改账本快照），且 `ledger_entry.freshness_state()` 在场且新鲜、`ledger_entry.verdict_facts()` 新鲜。`GQT_MUTATION_BASELINE_SOURCE=cold` 时取不到表，`data_convention` 条目一律 `guard_test_unverified`。无账本、账本不 fresh 或取表抛异常时 stderr 披露一次 `equivalence ledger: fresh verdict table unavailable (<异常>) — data_convention guard tests are guard_test_unverified this run`，同样按取不到表处理（软语义不变）。
- **逐个守护测试判定**，先命中者定结果：在红集里 → `guard_test_red`；不在身份集里 → `guard_test_missing`；都通过 → 绿。全部守护测试都绿才算过。

## 6. 输出键

除 [mutation-disclosures.md](mutation-disclosures.md) 登记移除的 `timeout_pinned` 一组外，本节的键都是加法键。

| 键 | 形状 | 何时出现 |
|---|---|---|
| `summary.equivalent_pruned` | `{enabled, rules, sites_before, sites_after, items, execution_cost_saved}`；`rules` 是 `{条目 id: 命中数}`，`execution_cost_saved` 是 `{mutants_pruned, note}` | 有系统条目命中时；dry-run 不落 |
| `summary.equivalent_pruned.items[]` | `{stable_id, rule, proof, line, column, kind, operator, original, mutated, source, category}`，`source` 恒为 `system` | 随上一键 |
| `summary.operator_type_filter` | `{条目 id: 命中数}`，与 `equivalent_pruned.rules` 同值 | 有系统条目命中时；串行、并发父层、dry-run 同口径 |
| `summary.equivalent_registered` | 数组，每项 `{entry, id, source, category, reason, premise, guard_tests, registered_by, date, review_status, match, stable_id}`；`source` 恒为 `project` | 非空时 |
| `summary.equivalent_ineffective` | 数组，字段同上但不带 `stable_id`，另加 `why`（取值见第 4 节） | 非空时 |
| `summary.registration_stubs` | 数组，每项 `{file, scope_id, scope_hash, site_index, line, column, kind, operator, original, mutated}`；只含进入执行面的位点 | 串行自规划路径恒在场（可为空数组）；并发父层与 worker 注入路径非空才落 |
| `summary.site_decisions` | `{stable_id: 触发器}`，取值见第 7 节 | 串行自规划、`--lines` 寻址、dry-run 的位点预估恒在场；并发父层非空才落；`--mutation` 单 id 运行不落 |

`entry` 与 `id` 同值，是项目条目的标签 `<label>`（见第 7 节）。dry-run 只落 `operator_type_filter` 与 `site_decisions`；`--lines` 与 `--mutation` 寻址路径不落 `registration_stubs`。等价位点、已沿用的位点、判为 uncovered 的位点、归 `load_time` 的位点与预算未触达的位点都没有登记桩。

## 7. `summary.site_decisions` 的取值

`<label>` 的唯一取号处是 `equivalent.equivalent_label`：系统条目为 `system:<条目 id>`；项目条目为 `project:<match.file>:<line>:<column>:<operator>:<date>`，其中 `operator` 取条目顶层的 `operator`，没有则取 `match.operator`。

| 类别 | 触发器 | 含义 |
|---|---|---|
| 不执行 | `equivalent(<label>)` | 命中等价账本 |
| 不执行 | `uncovered:no_mapped_tests` / `uncovered:not_covered` | 所在行没有映射测试 / 覆盖前置过滤判未覆盖 |
| 不执行 | `load_time` | 位点的折叠行不可插桩（module-scope / 声明行）且没有映射测试；`summary.load_time` 具名列出，见 [mutation-selection.md](mutation-selection.md)「默认 `--select line`」条 |
| 不执行 | `reused:killed` / `reused:suspect` / `reused:invalid_mutant` / `reused:nontermination_killed` | 上次结论沿用 |
| 不执行 | `budget_untouched` | 预算截断，未触达 |
| 执行 | `no_prior_manifest` | 该文件在当前键下首跑 |
| 执行 | `mutate_all` | `--mutate-all` |
| 执行 | `header_changed` / `scene_changed` / `scope_new` / `scope_changed` / `new_site` | 顶层声明变了 / 挂载场景内容变了 / scope 新增或文本变了 / 位点没有旧条目 |
| 执行 | `signature_drift` / `scope_hash_drift` | 位点内容签名对不上 / 旧条目的 scope 哈希对不上 |
| 执行 | `cert_missing` / `killer_changed` / `killer_not_selected` | 击杀证书缺失 / 证书失效 / 击杀测试不在该位点本次的选面里 |
| 执行 | `face_changed` | 无证书沿用的位点，测试面摘要变了 |
| 执行 | `retry:survived` / `retry:timeout` / `retry:run_error` / `retry:unknown_verdict:<旧值>` | 永远重跑的结论档 |
| 执行 | `executed` | 兜底值：位点没有任何更具体的触发器 |

各触发器的判定条件见 [mutation-execution.md](mutation-execution.md)「执行、kill 判定、差分与 resume v2」。

## 8. 寻址、dry-run 与具名失败

- **`--lines`**：与默认路径同一个判定函数，没有 manifest 或带 `--mutate-all` 也一样；等价位点不执行，在 `site_decisions` 里单列。
- **`--mutation <id>`**（`sitegate.decide_forced`）：寻址的位点命中账本即具名失败，exit `1`（stdout 有 JSON）。信封为 `ok=false`、`summary = {files, error}`、`failures = [{reason}]`，`error` 与 `reason` 同为 `--mutation targets an equivalent site (<label> at line <n>): the site is pruned by the equivalence ledger — rerun with GQT_MUTATION_EQUIVALENCE=0 to force execution`。dry-run 同一文案、同一信封。
- **id 的文件标签**：寻址匹配时归一为项目内相对路径（`planner.selection_preview`），绝对与相对两种写法寻址到同一位点；仍然对不上的 id 按原文具名失败。
- **`--dry-run`**：过账本与判定函数，`site_decisions` 在场；`plan_only` 形态没有位点可判，不落该键。其余键见第 6 节。
- **账本不合法**：exit `1`（stdout 有 JSON），零位点执行。
  - 单文件：`summary.run_error=true`，`summary.error` 为 `equivalence ledger invalid — zero sites executed: <原因>`，`failures[0].reason` 为 `equivalence ledger schema error: <原因>`。
  - 并发编排：该文件落一条 settled 记录，`summary.mutants=0`、`summary.error` 为 `<原因>`、`failures[0].reason` 为 `mutation setup failed: <原因>`；命令整体 `ok=false`。
  - `<原因>` 的形态：文件读不了是 `.gqt-equivalents.json unreadable: …`；不是合法 JSON 是 `.gqt-equivalents.json is not valid JSON: …`；顶层不是对象、`schema` 不符或 `entries` 不是数组是 `.gqt-equivalents.json schema mismatch: …`；条目级问题是 `.gqt-equivalents.json#entries[<i>]: <校验项>`，校验项包括条目不是对象、缺必填字段、`category` 或 `review_status` 不在词表、`match` 不是对象或缺键、`reason` / `premise` / `registered_by` / `date` 不是非空字符串、`guard_tests` 不是非空字符串的数组、`data_convention` 类的 `guard_tests` 为空。
  - 总开关关闭时不读账本，不触发。

## 9. 写入边界与版本化标识

- **写入边界**：gqt 对 `.gqt-equivalents.json` 只读，不写、不改名、不迁移；本文的键只出现在 stdout 的 JSON 里。
- **版本化标识**：账本 schema `gqt-equivalents/1`；`site_index` 是可选键，带上它不升 schema。续跑与证书的版本化标识（`OPS_VERSION`、`killer-cert/5`、`see1420-resume/2`）定义在 [mutation-execution.md](mutation-execution.md)。
