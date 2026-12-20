# measure 契约：静态检查（complexity / arch / parity / registry-diff）

> **CLI 入口**：`gqt measure complexity` / `gqt measure arch` / `gqt measure parity` / `gqt measure registry-diff`
>
> **源码入口**：`cli.py::cmd_measure_complexity`、`cmd_measure_arch`、`cmd_measure_parity`、`cmd_measure_registry_diff`；实现在 `complexity/gate.py`、`arch/gate.py`、`complexity/parity.py`、`registry/snapshot.py`
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；本文只定义本域的增量。全部分册的导航见 [../contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. `gqt measure complexity <paths...> [--warn 10] [--max 15]`

- 输入：一个或多个 `.gd` / `.py` 文件或目录。complexity 另扫 `.py`，arch / parity 只扫 `.gd`。
- **扫描面与剪枝**：complexity / arch / parity 共用 `scanwalk.iter_files` 这一个目录枚举出处。目录根之下，点号前缀的隐藏目录（含 `.venv` / `.git` / `.godot` / `.qa-cache`）与 `node_modules` 不递归；complexity 的 `.py` 面沿用同一规则。显式传入的路径本身位于隐藏目录下时仍生效——剪枝只作用于枚举根之下发现的子目录。点号开头的文件不剔除（parity 也扫点号开头文件，三命令的 `.gd` 集合一致）。目录符号链接不跟随；后缀匹配的文件符号链接（含断链 / 环 / 指向不可读位置）进入候选并在读侧按不可读记账，后缀不匹配的符号链接忽略。不可读目录 / 条目按不可读文件同纪律处理：单个 JSON、零 traceback；arch / complexity 进 `unparseable` 并计入 gate，parity 进 `read_error` / `cc_unmeasured`。
- 阈值语义：`> max` → violation（fail）；`warn < cc <= max` → warning（不 fail）。`--max` 降到 `--warn` 之下时 warn 与其合并（`warn = min(warn, max)`）。
- 不可转换文件（gd2py 转换失败或转换产物校验失败）计为 failure（unmeasured = fail signal，绝不静默跳过）；`failures[].reason` 以 `convert_error:` 开头，带 GDScript 文件路径、失败阶段、可映射的 GDScript 行号与可行动原因。真实读取失败仍走既有 `unreadable:` 形态。
- `ok = 无 violation、无 unparseable，且整体存在候选文件`：全部路径零候选（存在但无 `.gd`/`.py` 文件）→ `ok=false`，`failures[].reason` 以 `no_candidate_files` 开头；多路径中个别路径零候选 → `summary.empty_paths` 点名，`ok` 不翻。
- 输出：`summary: {functions, max_seen, violations, warnings, unparseable, scanned_files, empty_paths}`；`failures` = violations（含 file/name/line/complexity/threshold）+ unparseable（+ 整体零候选的 `no_candidate_files` 条目）；`warnings` 同构独立数组。输出顺序保持全部 `.gd` 在前、全部 `.py` 在后。`scanned_files` 为实际进入扫描面的候选文件数（区分空扫描与已扫描且干净）。

## 2. `gqt measure arch <paths...>`

- 输入：一个或多个 `.gd` 文件/目录（gdtoolkit AST 静态检查；扫描面与剪枝同 complexity，见上条）。
- 规则 id 开放枚举（只加不减），v1：`core/extends-whitelist`（extends 白名单：RefCounted/Resource 等纯数据基类）、`no-engine-api`（禁引用 Node/SceneTree/Engine/Input/get_tree/get_node 等引擎全局/场景树入口，含类型注解形态）、`no-bare-global-random`（禁裸全局随机 randi/randf/randfn/range 版本/randomize；文件内显式 `RandomNumberGenerator` 在场时成员调用形式放行）。
- **extends 覆盖面**：`core/extends-whitelist` 同时覆盖顶层两行写法、同行 `class_name X extends Y` 与内部类 `extends Y`。同一个 extends 的基类 token 由 extends 规则独占，`no-engine-api` 不对同一基类重复计数。
- 输出：`summary: {files, violations, unparseable, scanned_files, empty_paths, by_rule}`；`failures` = violations（file/line/rule/message）+ unparseable（不可解析 = fail signal）+ 整体零候选的 `no_candidate_files` 条目（`reason` 以 `no_candidate_files` 开头）。`files` 仍为违规文件数；`scanned_files` 为实际进入扫描面的候选 `.gd` 文件数，区分空扫描、已扫描且干净、存在违规/不可解析三种状态；多路径中个别路径零候选由 `empty_paths` 点名且 `ok` 不翻。gdtoolkit 解析失败归 `convert_error:` 前缀（含 GDScript 路径/行号/阶段与可行动原因）；真实读取失败为 `unreadable:`。`ok` = 无违规、无 unparseable 且整体存在候选文件。
- exit 0/1，统一 JSON 契约。

## 3. `gqt measure parity <paths...> --project-root <root> [--report parity.json] [--registry-out reg.json]`

三个面，全部 **diagnostic-only**：`ok` 只表示命令完整执行，车道异常是数据不是 exit code——机器判定交给 jq 门；不接 CI、不设阈值、无均分。

全量逐函数 CC parity（`parity/1`）。oracle = registry func_def 条目（原始 AST 决策点计数，radon 记录绝不当 oracle）；radon 记录来自与 collector 完全相同的 convert+sanitize 管线。配对 = 文件内按裸名分组、**出现序 1:1**（radon 记录按 lineno 排序恢复源码序——fixture 实证 cc_visit 输出序在有 class 时非源码序）；同名计数不符时整组 `identity_mismatch`，绝不折叠。

**扫描面**：parity 与 complexity / arch 共用 `scanwalk.iter_files`，只收 `.gd`；目录根之下的隐藏目录（`.` 前缀）与 `node_modules` 不递归，显式传入的隐藏目录路径本身仍生效，点号开头文件不剔除。目录符号链接不跟随；后缀匹配的文件符号链接在读侧按不可读记账，后缀不匹配的忽略。不可读目录 / 条目、符号链接成环按单文件隔离：`parse="read_error"`、计入 `summary.unparseable` 与 `summary.read_error`（`cc_unmeasured` 一条）。真实语法错误（gdtoolkit 解析失败）`parse="error"`、计入 `summary.unparseable` 与 `summary.parse_error`（`cc_unmeasured` 一条）。gd2py 转换或转换产物校验失败归 `parse="convert_error"`、计入 `summary.unparseable` 与 `summary.convert_error`（`cc_unmeasured` 一条），`files[].reason` 以 `convert_error:` 开头并指向 GDScript 文件路径、失败阶段、可映射的 GDScript 行号与可行动原因，不得只暴露不可见中间产物的 Python 行号。三类错误文件各走一条 `cc_unmeasured` 伪行并计入 `closure_ok` 基线；stdout 仍是单个 JSON、零 traceback。

七车道：`match`（忠实）/ `lambda_gap`（宿主低估=其 lambda_gap，已披露）/ `lambda_disclosed`（lambda 条目无 radon 对应，预期盲区）/ `missing_in_radon`（1:0，可调用名被消毒改名——消毒面为全部 Python 关键字按位置判定，任何被改名的函数名/类声明名都落此车道，如名为 `def`/`from` 的函数）/ `identity_mismatch`（同名计数不符或 radon 多出，fail-loud）/ `mismatch`（其余差值=第二层转换缺陷）/ `cc_unmeasured`（parse 失败按文件隔离）。

闭合不变量（机器可查）：七车道行数之和 == `func_entries + lambda_entries + parse_error + read_error + convert_error`；`summary.closure_ok` 即其判定。`parse_error` / `read_error` / `convert_error` 各按文件计一条 `cc_unmeasured` 伪行并为基线贡献 +1，正常/语法错误/读取失败/转换失败四类文件并存时闭合成立。`inner_class_files` / `inner_class_method_entries` 为 census 形状值，`lambda_gap_total` 为宿主 gap 幅度之和（区别于 `lambda_gap` 车道行数——行数按宿主计）。

**输出路径写失败**：`--registry-out` 与 `--report` 写不出去（父目录不存在、不可写等）均为 exit 1 的统一失败信封（[envelope.md](envelope.md)「运行期失败信封」），文案带目标路径与原因，不自动建目录：`--registry-out` → `snapshot write failed: <路径>: <原因>`；`--report` → `parity report write failed: <路径>: <原因>`。两份都请求时先写快照、后写报告：快照写失败则报告不写；快照已落盘而报告写失败时，信封点名报告，快照留在盘上，不出现假 `ok=true`。

## 4. `--registry-out reg.json`（`func-registry-snapshot/1`）

多文件 registry 快照：`{snapshot_version, project_root, summary{func_entries, lambda_entries, unparseable, inner_class_files}, files{relpath: func-registry/1}}`。本形态是 `registry-diff` 接受的唯一输入形态，校验规则见本文 registry-diff 一节。`func-registry/1` 条目字段：`fid`（`relpath::Scope.name`，同类出现序 >1 加 `#k`）、`kind`（func_def|lambda）、`lex_scope`（class 链）、`occurrence`、`static`（穿透单计）、`instrumentable`（inner class 方法 false）、`start_line/end_line`（叶 token 算法）、`body_hash`（span sha1 前 12）、`cc_oracle`（1+自身决策点；lambda 即自身 CC，不据此出分）、`lambda_gap`（仅宿主）；lambda 条目带 `host_fid` 回指，fid 形如 `...::host.<lambda#k>`。parse 失败文件 `entries=[]` 且 `parse:"error"`。文件级 `inner_classes` 清单为诊断字段。

## 5. `gqt measure registry-diff <old.json> <new.json> [--out diff.json]`（`func-registry-diff/1`）

statuses：`unchanged` / `edited`（同 fid body_hash 变）/ `added` / `removed` / `identity_changed_candidate`（removed∩added 且 body_hash 一致——机器候选，`human_final:true`，不得自动计收益）/ `removed_identity_candidate`（removed 行被配对进候选后的状态；summary 的 `removed` 计数同时含 `removed` 与 `removed_identity_candidate` 两类行）。scope escape 规则（L1）：`escape_dir`（路径落入 `gherkin/generated/`、`.godot/`、`addons/`）、`lambda_kind`、`moved_into_inner_class`；escape 行单独计数、**永不计入治理净收益**——机器门 `governance_net.countable_added == added - scope_escape`。

**输入形态校验**：两份输入都以 `func-registry-snapshot/1` 的产出形态为准（见本文 `--registry-out reg.json` 一节），diff 解引用到的字段全部校验，任意 JSON 值都是具名结果。不合规即 exit 1、stdout 恰好一个 `ok=false` JSON：`summary.error` 为校验明细（带快照路径与出错位置），`failures[0].reason` 带稳定前缀 `snapshot format invalid: <明细>`。校验点自外向内，首个不合规处即止：

- 顶层不是 JSON 对象（如数组）；
- `snapshot_version` 不等于 `func-registry-snapshot/1`（含缺失）——`{}` 与 parity 报告都落在这里：``snapshot <路径> has snapshot_version <实际值>, expected 'func-registry-snapshot/1' — re-snapshot with `gqt measure parity --registry-out` (parity reports are not snapshots)``；
- `files` 不是对象（含缺失）；`files[<rel>]` 不是对象；
- `entries` 在场但不是列表；条目不是对象。`entries` 缺省按空列表，`parse:"error"` 的文件照常通过；
- 条目缺 `fid` / `body_hash` / `kind` / `lex_scope` 任一键；`fid` 不是字符串（它是 diff 的身份键）。`body_hash` / `kind` / `lex_scope` 只要求在场，不约束取值类型。

文件缺失或不是 JSON 沿用既有具名失败 `snapshot load failed: <原因>`。合法快照的行为不变（治理判定与各 status 不受影响）。

**`--out` 写失败**：差分写不出去（父目录不存在、不可写等）为 exit 1 的统一失败信封，文案 `snapshot write failed: <路径>: <原因>`（差分与快照走同一落盘函数，前缀相同）。

## 6. 解析面与消毒面（complexity / arch / parity 共用）

- **GDScript 解析面**：三个命令与 risk、registry、mutation、coverage 共用 `gdtoolkit` 的 lark 语法，外加仓内的运行时语法覆盖层（`grammar_override.py`）。Lua 风格字典（`{key = value}`）的键可以是标识符或字符串字面量——单引号、双引号、raw（`r"…"`）与三引号都接受，同一字典里标识符键与字符串键可以混排——与 Godot 4.6 引擎的合法面一致。数字键、表达式键、`&"a"` StringName 键，以及同一字典里等号与冒号两种风格混排，按引擎同款拒绝，落 `convert_error`。
- **已知多收面**：GDScript 保留字作等号字典键（如 `{true = 1}`、`{if = 1}`）解析器接受、引擎拒绝。这是上游语法本就有的行为，本工具不拦；范围与实测见 [ADR-0026](../adr/0026-d003-runtime-grammar-override.md)。
- **中间 Python 的消毒面**：gd2py 把 GDScript 标识符原样写进中间 Python，与 Python 关键字同名的标识符会让产物非法。消毒只在内存里的中间产物上进行：关键字 token 处于标识符位置——下一个有效 token 是 `=`（赋值目标），或前一个有效 token 是 `def` / `class` / `for`（函数名、类声明名、循环变量）——时改名，其余位置（真关键字、`= None` 这类字面量）原样保留；行结构不变，GDScript 源码不写回。被改名的函数名或类声明名在 parity 落 `missing_in_radon`，在 risk 落 `sanitized_ir_projection`。
- **漂移**：上游 `gdscript.lark` 里被覆盖层钉住的规则缺失或重复时抛具名 `GrammarDriftError`，三个命令都以单 JSON 信封、exit `1` 失败，不计入单文件的 `convert_error` 或 `unparseable`。
