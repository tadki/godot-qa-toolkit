# 账本统一选测与插桩差集契约

> **CLI 入口**：无直接 CLI 子命令；统一经 Python 公开门面调用（原生续新闭环见 [ledger-renewal.md](ledger-renewal.md)）。
>
> **源码入口**：`attrmap/ledger_select.py`（选测与插桩差集唯一实体实现）、`attrmap/ledger_csv.py`（CSV 纯原语与读表存储）；薄委托门面 `attrmap/ledger_entry.py`、`attrmap/map_read.py`、`attrmap/map_contract.py`、`attrmap/ledger_query.py`
>
> 新鲜度判据单源与账本存储字段见 [ledger-interface.md](ledger-interface.md)；`line_to_features`/`measure-map` 投影键见 [measure-map.md](measure-map.md) 第 4 节；公共信封与退出码见 [envelope.md](envelope.md)；导航入口 [contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. 公开入口、单源与薄委托关系

- **唯一实体源**：`attrmap/ledger_select.py` 的 `select_tests_for_changes`（选测集合）与同模块插桩差集函数（`compute_instrument_targets` 直接复用其结果，不二次实现）。
- **公开四入口同一单源（C1）**：`ledger_entry.select_tests`、`map_read.select_tests`、`map_contract.select_tests`、`ledger_query.select_tests` 签名均为：

  `select_tests(project_root, changed_files=None, *, include_declared=True, include_static=True, env_subkey_provider=None) -> dict`

  四个入口只做函数内惰性导入 `ledger_select` 并调用 `ledger_select.select_tests(...)`（返回同样的三键）。`ledger_query` 旧 R5 选测实现体（`_record_scan`/`_static_scan`/`_declared_scan` 等）已删除，不保留第二份选测逻辑；`map_contract` 原直接 import re-export 改为薄委托函数。对同一输入四入口返回 deep-equal，且在 `ledger_select.select_tests` 上打补丁可同时截获四个入口。

## 2. 函数签名与返回 schema

### 2.1 `select_tests(...) -> dict`（公开四入口与 `ledger_select.select_tests` 同签名）

返回 JSON 可序列化三键：

| 键 | 类型 | 定义 |
|---|---|---|
| `scripts` | `list[str]` | 选中执行项，排序去重：GUT 为 `res://` 脚本路径；Gherkin 为 `res://<feature_path>` |
| `expired_unfilled` | `list[str]` | 过期未补记录的记录 `identity`（`rec["identity"]` 原值，非脚本路径），排序去重；满足 I-A（每条记录的执行脚本均在 `scripts` 内，见第 4 节） |
| `sources` | `dict[str, list[str]]` | `{script: sorted 来源列表}`；键集恒等于 `set(scripts)` 且每个列表非空；来源严格 ∈ `{"record", "declared", "static"}`（`record` 探针记录轨、`declared` 人填声明轨、`static` 静态发现/引用轨） |

### 2.2 `ledger_select.select_tests_for_changes(project_root, changed_files=None, *, include_declared=True, include_static=True, env_subkey_provider=None, old_text_provider=None, csv_reads=None, context=None, include_expired_unfilled=True) -> dict`

返回四键：`scripts`、`expired_unfilled`、`sources`（与 `select_tests` 逐值相等）加 `instrument_targets`（`list[str]` 本轮插桩生产 `.gd` 差集，规则见第 5 节）。`select_tests` 只是该四键字典取前三键的薄封装。可选参数 `old_text_provider` 供 B05 续新与回放脚本注入旧 CSV 文本回调（在一次选测调用内对同一 CSV 至多调用一次，局部 `old_texts` 缓存）；`csv_reads` 供注入内存 `csv_reads` 文档，传入后**快照 diff、CSV 新增快照判定与读表记录轨统一使用这一份内存文档**（均不读磁盘 `csv_reads.json`），缺省 `None` 时三者共用同一份从磁盘 `csv_reads.json` 加载并缓存在本次调用上下文里的文档（`ledger_store`/`gdself` 数据仍从账本缓存读取）。B06d-2 新增 `context`（`ledger_cache.build_select_context` 产物，复用其静态索引/记录集/生产全集/声明依赖，失效即自动重建，契约见第 7 节）与 `include_expired_unfilled=False`（批量回放省略全库 `expired_unfilled`，`scripts`/`sources` 不变）；两者缺省时行为与引入前逐项一致。公开 `select_tests`（四门面）签名不含这两参、保持原签名不变。

### 2.3 `ledger_select.compute_instrument_targets(project_root, changed_files=None, *, selection=None) -> list[str]`

本轮插桩差集唯一公开入口，返回排序去重的仓相对 `rel` 列表（不含 `res://`）：

- `selection is not None` 且含非 `None` 的 `instrument_targets` 键时，直接返回 `sorted(set(selection["instrument_targets"]))`（不重算、不调 `select_tests_for_changes`）。
- 否则调用 `select_tests_for_changes(project_root, changed_files)` 并取其 `instrument_targets` 去重排序返回。

### 2.4 `ledger_select.classify_change(project_root, rel, *, index=None, heads=None, records=None) -> str`

公开变更类型标签判定（内部 `_classify_rel` 单点实现，选测与插桩差集共用同一分类结果）：

- 返回词表：`"test_changed"`、`"test_removed"`、`"prod_changed"`、`"prod_new"`、`"prod_removed"`、`"helper_changed"`、`"scene"`、`"feature"`、`"gherkin_harness"`、`"csv"`、`"global_config"`、`"other"`。
- 分类优先级（先匹配先归类）：
  1. `.feature` 结尾（**先于 `addons/gqt_gherkin/` 前缀判定**，单 feature 不走全 harness 轨）→ `"feature"`；
  2. `addons/gqt_gherkin/` 下其余文件（含 harness/适配 `.gd`、`schema.json` 等）→ `"gherkin_harness"`；
  3. `.gd` 结尾 → 按 GUT 测试身份（索引 `gut_test`；索引外文件回退 `tests/` 下 `test_` 前缀）区分测试脚本与非测试 `.gd`：
     - 测试脚本：盘上在 → `"test_changed"`（改与增同标签）；盘下无 → `"test_removed"`。
     - 非测试 `.gd`：盘下无 → 在原 `target_files` 或记录 `lines` 中则 `"prod_removed"`，否则 `"helper_changed"`；盘上在 → 在生产宇宙 `production_gd_universe` 内且已在 `target_files`/`file_identities`/记录 `input_files` 之一 → `"prod_changed"`，在生产宇宙内不在已知面 → `"prod_new"`（首次无账本 `file_identities`/`target_files`/`input_files` 均空故全部按 `prod_new`）；不在生产宇宙但在原 `target_files` → `"prod_changed"`，其余 → `"helper_changed"`。
  4. 非 `.gd`：`project.godot`/`.gutconfig.json`/`.gqt-scope.json` → `"global_config"`；`.tscn` → `"scene"`；`.csv` → `"csv"`；其余 → `"other"`。

## 3. 输入归一与开关语义

- **`changed_files` 归一**：`None` 保留为 `None`（特殊 R5 语义，见第 4 节）；列表逐项剥 `res://` 前缀、`./` 前缀，绝对路径 resolve 后取相对项目根（**不在项目根下抛 `ValueError`**），去重排序为仓相对 `rel`。
- **`include_declared=True`**：默认把声明轨并入 `scripts`（只增不减）；`False` 时不并入声明来源（记录轨中因其它原因已选中的脚本仍保留）。
- **`include_static=True`**：默认并入各标 `static` 来源的轨（直引、穿透消费者、`prod_new` 全量轨）；`False` 时不并入标 `static` 来源的轨，`record` 轨不受影响——因此关闭任一来源开关产出的 `scripts` 是默认开启时的子集。
- **`env_subkey_provider`**：透传给 `ledger_key.record_mismatches` 用于记录失配判定（与 `expired_unfilled` 计算共享同一局部 `provider_cache`/`sha_cache`）。

## 4. 逐变更轨选测公式（显式 `changed_files` 时取并集）

`gdself.build_index` 每次 `select_tests` 调用内至多建一次并在本次调用内共享；所有 `query_consumers` 传 `index=共享索引`、`hub_fanout=10**9`（关闭默认 hub 扇出截断），`tests_dir` 传 `<root>/tests`；GUT 可执行测试判定统一读索引 `gut_test` 标记。`lines` 覆盖判定要求当前记录 `lines.get(rel)` 非空（含 `lane="test"` 与 `lane="script"` 夹具窗口记录；窗口记录执行脚本为脚本 `res://` 路径，不要求记录当前 fresh）。

| `kind`（标签） | `scripts` 贡献与 `source` 标签 |
|---|---|
| `test_changed` | 仅自身 `_as_res(rel)`（`record`）。不额外拉取引用它的其它测试、不插桩 |
| `test_removed` | 不贡献 `scripts`；把 `res://<rel>` 记入剔除集，从最终 `scripts`/`sources`/`expired_unfilled` 中剔除（**已删测试即使被 `decl_deps` 声明点名也不复活**，D6） |
| `prod_changed`（改老 `.gd`，含老文件新写函数） | ① `lines` 非空覆盖 `rel` 的当前记录执行脚本（`record`）∪ ② `rel` 第 1 跳（`max_depth=1`）`gut_test` 消费者（`static`）（D2） |
| `prod_new`（新增生产 `.gd`；**P8**） | **全部 GUT 可执行测试脚本**（`toolchain_face.gut_test_scripts` 全量）∪ **全部 Gherkin `.feature` 项**（盘上 `map_facts.features_disk_sha256` 各 `rel` 的 `res://` 形式 ∪ 当前 `arm="gherkin"` 记录 `feature_path` 的 `res://` 形式）；来源一律标 `static`（D16/P8） |
| `prod_removed`（删生产 `.gd`） | 三集并集（D4）：① `lines` 覆盖 `rel` 的记录脚本（`record`）；② 第 1 跳非 `gut_test` `.gd` 消费者集合 `C` 中每个 `c` 的 `lines` 覆盖记录脚本（`record`）∪ `c` 的穿透 `gut_test` 消费者（`max_depth=32`，`static`）；③ `rel` 的穿透 `gut_test` 消费者（`max_depth=32`，含第 1 跳直引，`static`）。已删 `rel` 本身不加进 `scripts` |
| `helper_changed`（mock/helper `.gd`） | `input_files` 含 `rel` 键（排除 `\u0000decl_deps` 保留键）的当前记录脚本（`record`）∪ 穿透 `gut_test` 消费者（`max_depth=32` 穿透 helper 链停在 `gut_test`，`static`）（D5，替代零重跑） |
| `scene`（`.tscn`，D15） | 先经 `gdself.query_targets` 取 `kind=="gd"` 挂载脚本集合 `S`（`rel` 形式排序）：① `S` 含分类为 `prod_new` 的脚本 → **挂新脚本按新增代码处理**（并入 `prod_new` 全量规则，`static`），优先于无人引用空规则；② 否则，若 `rel` 在盘上且为新增（不在 `file_identities`/`input_files`）且第 1 跳消费者列表 `c1` 为空 → **新增且无人引用不选任何测试**（空贡献，`instrument_targets` 亦空）；③ 其余（挂老脚本改、有人引用的新增、删场景保守轨）→ `c1` 中 `gut_test` 项（`static`）∪ `S` 各挂载脚本 `lines` 覆盖记录脚本（`record`）；若 `rel` 盘下已删除且 `S` 为空，再兜底并入 `lines` 覆盖 `rel` 的记录脚本（`record`） |
| `feature`（单 `.feature`） | 盘上存在 → `res://<rel>`（`record`）；盘上已删不贡献。**绝不通过 `query_consumers` 拉取 GUT 测试**（D6/范围 9） |
| `gherkin_harness`（`addons/gqt_gherkin/` 非 `.feature`） | 当前 `arm="gherkin"` 记录的 `res://<feature_path>` 执行项（`record`），不选任何 GUT 脚本（范围 9） |
| `global_config` | 当前 `record_mismatches` 非空记录的执行脚本（`record`）；无失配记录时空贡献 |
| `csv` | 按 D17 精确三轨（合法数值窄搜 / 全表搜）与 CSV 新增三情况执行，完整公式见第 8 节；CSV 永不进插桩差集 |
| `other`（其它资源） | `input_files` 含 `rel` 的当前记录脚本（`record`）∪ 穿透 `gut_test` 消费者（`max_depth=32`，`static`） |

- **声明轨并集（D7）**：在自动轨之后执行。当 `include_declared=True` 且 `changed_rels` 非空时，遍历 `load_decl_deps` 的 `deps`：`deps[key]` 列表任一项归一字符串出现在 `changed_rels` 集合内 → 将 `key` 解析为脚本路径（Gherkin/脚本取 `res://` 形式，`::` 后测试名截掉，非 `res://` 补前缀）以 `declared` 来源并入。声明并入在自动轨之后且不做后续删减（仅受 D6 已删测试脚本剔除保护），声明文件本身不进 `instrument_targets`。
- **`changed_files=None` 语义（R5 兼容）**：不分类、不建 `gdself` 索引、不跑声明扫描；选当前 `record_mismatches` 非空的全部当前指针记录执行脚本（`record`），`expired_unfilled` 为这些记录的 `identity`（`instrument_targets` 为 `[]`）。`changed_files=[]`（显式空列表）则各变更轨零贡献，`scripts` 仅来自可能的声明匹配（无声明匹配则 `[]`），`expired_unfilled` 为 `[]`。

### `expired_unfilled` 一致性契约（I-A 恒成立）

用与选测共享局部 `sha_cache`/`provider_cache` 的 `ledger_key.record_mismatches(root, rec, decl_deps=..., env_subkey_provider=...)` 逐当前指针记录求失配（每记录单次调用内至多算一次）：

1. 相关判定：当 `changed_rels is None` 时 `bool(mm)`；否则存在 `m` 满足 `m.get("file") in changed_rels` 或 `m.get("reason") == "declared_changed"`。
2. 收录条件：相关记录且其执行脚本项（Gherkin 取 `res://<feature_path>`，其余取 `identity` 的 `::` 前段并保证 `res://` 前缀）在最终 `scripts` 内。取 `rec["identity"]` 排序去重。

由此 **I-A（`expired_unfilled` 中每条记录对应的执行脚本都在 `scripts` 内）由构造恒成立**；在发生 D6 删测试剔除、无人引用新场景剔除之外的常规轨中，也满足原 I-B（因本次变更文件失配或 `declared_changed` 的当前记录全部列入，非本次变更失配不混入——`changed_files=[]` 时恒为 `[]`）。

## 5. 插桩差集 `instrument_targets` 公式

由同一 `changed_files` 分类结果计算（不另起分类）：

- `changed_files is None` → `[]`（未给显式变更集，插桩差集由续新侧另算）。
- 否则取所有分类为 `prod_changed` 或 `prod_new` 的 `rel` 中**盘上仍存在文件**者，去重排序（仓相对 `rel`）。

因此：改老 `.gd` 只插改动 `.gd`；新增 `.gd` 只插新增 `.gd`（多个新增返回全部新增生产 `.gd`）；删 `.gd` 不含已删文件；测试改/增/删、helper/mock、纯 `.tscn`（即使挂新脚本触发全量选测，纯场景参数本身不贡献 `.gd` 插桩目标；若同一调用 `changed_files` 同时含新脚本 `.gd` 则含该新 `.gd`）、`.feature`、CSV（无论合法数值改、全表搜或 CSV 新增触发全量选测）、声明文件均不贡献插桩目标。

## 6. 错误出口与写入边界

- `decl_deps.json` 非法 JSON 或 schema 不符（`ledger_store.load_decl_deps` 校验）：任何 `select_tests` 入口抛 `MapContractError` fail-loud，不静默丢声明（P5）。
- `changed_files` 含项目根之外绝对路径：抛 `ValueError`。
- 账本 `object_missing` 等指针异常不由 `select_tests` 单独抛错（按 `current_records` 跳过缺对象，失配披露归 `records_state`）。
- **写入边界**：`ledger_select` 全部公开函数**只读零写盘**（不写 `.qa-cache/ledger-v1/`，不写 `decl_deps.json`/`csv_reads.json`，不读写 `attribution-map.json`，不拉起引擎）。`gdself` 索引、`sha_cache`、`provider_cache`、`rec_mm`/`old_texts` 缓存全部挂在单次调用的局部上下文 dict 上，模块级只有常量与函数映射表（E2 零新增可变状态）。

## 7. 依赖边界与后续批次切源点

- `ledger_select` 模块级只 import 标准库 `pathlib` 与同域 `ledger_csv`、`ledger_key`、`ledger_store`（依赖单向 `ledger_select → ledger_csv → ledger_store`）；严禁 import `ledger_query`、`map_contract`、`map_read`、`map_status`、`map_fresh`、`map_decision`、`ledger_projection`、`verdict_source`（模块级与函数内同禁）。`gdself`、`toolchain_face`、`map_facts` 仅函数内延迟取公开入口。`ledger_csv` 模块级不 import `ledger_select` 或任何选测器，只提供 CSV 纯原语与读表存取。
- 后续批次衔接（B05a 当前态）：原生续新闭环已由 `ledger_cycle` 交付，`ledger_entry.refresh_ledger`/`select_and_renew` 薄委托该闭环，CSV `input_files` 精确纳入已替代 `_csv_content_rels` 窄口径；旧 `ledger_gate.rerun_plan` 保留给未迁 `map_status` 至 B08 统一切源（B05a 不半切，详见 `ledger-interface.md` §11.1/§11.4）；B05b 交付 §SPEC-010 `tests/integration/check_see1794_select_replay.py`，B06 交付 §SPEC-009 回放脚本与 KOL 侧真实 JSONL（均直接复用 `ledger_csv` 公开纯函数与 `select_tests_for_changes`）。

## 8. CSV D17 选测、`ledger_csv` 原语与 `csv_reads` 存储契约（B04）

### 8.1 CSV 新增 vs 既有 CSV 判定与 diff 来源

`classify_change` 将 `.csv` 统一标为 `"csv"`；进入 CSV 轨后在 `_select_one_csv` 细分：

- **CSV 新增**（同时满足）：`rel` 盘上存在、不在 `csv_reads.tables` 快照键内、不在任何当前记录 `input_files` 键内、不在 `heads.target_files` 内、`old_text_provider(rel)` 不为非 `None` 值（注入旧文本说明非新增）。首次无账本且无 `csv_reads` 的新 CSV 满足此条件。
- **既有 CSV 变更**（含删 CSV 与非新增但缺快照的修改）：diff 旧侧来源优先级为：`old_text_provider(rel)` 返回的字符串（调 `diff_csv(old_text, new_text)`）> `csv_reads.tables[rel]` 快照（调 `diff_snapshot(snapshot, new_text)`）> 两者皆无（传 `snapshot=None` → `diff_tables(None, ...)`，`no_old=True`、`mode="full"`）。`new_text` 为盘上现读文本（CSV 已删时为空串，触发全表结构分支搜旧表名字）。

### 8.2 合法数值判定与 `mode` 取值（写死规则，不猜业务值域）

- **变更格合法数值 `_is_legal_number(raw)`**：`s = str(raw).strip()` 须同时满足：
  1. 非空且不含下划线 `"_"`（防 Python `float("1_0")` 误收 GDScript 非法字面量）；
  2. 可被 `float(s)` 解析（`ValueError` 一律 False，如 `"-abc"`、`"abc"`、`"."`）；
  3. `math.isfinite(v)` 为 True（排除 `"nan"`、`"inf"`、`"infinity"` 与 `"1e999"` 溢出为 inf）；
  4. `v >= 0.0`（**负数如 `-5.0` 在本纯原语层判为「非确定业务合法」**：负数值是否允许取决于具体表业务域约束，拿不准时保守按全表搜分支处理，确保不会漏掉因负数约束产生的非预期红脚本——与真机扰动 6 `base_click_value` 1.0→-5.0 全表宽度 28/28 实测一致；搜全表是搜被改行的超集，绝不比窄搜漏选）。
- **`diff_tables` 返回字典键**（JSON 可序列化）：
  `mode`（`"value"` | `"full"`）、`is_legal_value_change`（bool，等于 `mode=="value"`）、`no_old`（bool，旧表是否为 `None`）、`header_changed`（新旧表头列表序列不等）、`row_count_changed`（数据行数不等）、`row_keys_changed`（首列行标识排序列表不等）、`structure_broken`（任一表头为空、或存在重复行标识、或任一数据行格数 ≠ 表头列数；无旧表时恒 `True`）、`added_keys`/`removed_keys`（排序的新增/移除行标识列表）、`old_row_keys`/`new_row_keys`（按行序行标识列表）、`changed_rows`（`[{"row_key", "index", "changed_cols", "new_cells"}]`，按新表行序记录匹配 `row_key` 下发生值变化的格）、`old_headers`/`new_headers`、`value_row_names`（变更行非首列中符合 `^[A-Za-z_][A-Za-z0-9_]{1,63}$` 且非数值的名称类格词，用于数字 ID 行的名称列补充搜索）、`all_name_terms`（新旧全表这类名称词并集）。
- **`mode == "value"`（合法数值窄搜）当且仅当**：`old_table` 非 `None`、`structure_broken`/`header_changed`/`row_count_changed`/`row_keys_changed` 全为 `False`、`added_keys` 与 `removed_keys` 均为空、`changed_rows` 非空且其中所有 `new_cells` 格值全部通过 `_is_legal_number`。其余一切情况（含完全相同无格变化）均为 `"full"`（全表搜保守轨）。未发生变化的文本列（如 `note`）不进入 `new_cells`，不影响合法数值判定。

### 8.3 搜索词构造与代码名字匹配

- `search_terms_for_diff(diff) -> {"mode", "row_keys", "columns", "terms"}`（三个列表均去空白后排序）：
  - `mode=="value"`：`row_keys` = 变更行 `row_key` ∪ `value_row_names`；`columns` = 变更列 `changed_cols` 的 `column_name_variants` 并集；`terms` = 两者并集（**不含无关行标识**）。
  - `mode=="full"`：`row_keys` = 新旧 `row_keys` 并集（含被删旧行标识）∪ `all_name_terms`；`columns` = 新旧表头全部列名的 `column_name_variants` 并集（含旧列名，表头改名也能搜到引用旧列名代码）；`terms` = 并集。
- `pascal_to_snake(name)`：`UnlockCost`→`unlock_cost`、`URLValue`→`url_value`、`DTUnlockCost`→`dt_unlock_cost`；`snake_to_pascal(name)`：`unlock_cost`→`UnlockCost`；`column_name_variants(name)`：非空原名 + `pascal_to_snake`（原名含 `_` 时再加 `snake_to_pascal`）排序去重。
- `code_matches_terms(code_text, terms) -> bool` 与 `code_files_matching_terms(project_root, terms) -> list[str]`：
  - 先用 `gdscan.strip_comments` 剥注释（字符串字面量本体保留）。
  - 搜索词分两组用预编译联合正则按**前后 token 边界**匹配（非裸子串）：
    - 标识符形词（`^[A-Za-z_][A-Za-z0-9_]*$`）：边界排除 `[A-Za-z0-9_]`，**不排除 `.`**（`r.UnlockCost` 属性访问可命中 `UnlockCost`/`unlock_cost`，而 `MyUnlockCost`/`UnlockCostExtra` 不命中）。
    - 非标识符词（数字行标识如 `"1"`、连字符或中文 key 等）：边界排除 `[A-Za-z0-9_.]`（含 `.`），因此 `"1"` 不命中 `"10"`、`1.5`、`v1`，但命中字符串字面量 `"1"` 与独立数字 token。
  - `code_files_matching_terms` 经 `gdscan.iter_project_sources` 扫描并跳过非 `.gd`、任一层点开头目录（含 `.qa-cache`/`.godot`）及 `addons/gut/`，返回排序仓相对 `rel` 列表；`terms` 为空返回空。

### 8.4 CSV 选测三轨与新增三情况（聚合唯一在 `ledger_select`）

`ledger_select` 的 CSV handler（`_track_csv`）把下述各轨并入公共 `scripts`/`sources` 累加器（来源词表仍只有 `record`/`declared`/`static`，随后声明轨照常只增不减并集，不截断）：

- **既有 CSV `mode=="value"` 三轨**：
  1. **读表记录轨**：`ledger_csv.tests_reading_csv(root, rel, csv_reads=<ctx 当前 csv_reads 视图>)`（恒传 `_csv_reads_doc(ctx)` 的同一文档；`row_keys=None` 不过滤行，即该视图内读过该 CSV 的全部测试）返回的 `res://` 脚本，来源 `record`。
  2. **搜被改行名字代码记录轨**：`G = code_files_matching_terms(root, search_terms_for_diff(diff)["terms"])`；对 `g ∈ G` 并入其 `lines` 非空覆盖记录的执行脚本（`record`），`include_static=True` 时再并入 `g` 的穿透 `gut_test` 消费者（`max_depth=32`，`static`）以及当 `g` 本身是 GUT 测试脚本时其自身（`static`）。
  3. **直接写路径测试轨**：`include_static=True` 时对 `rel` 调穿透 `query_consumers` 取 `gut_test` 项（`static`，`max_depth=32`）——命中源码中直接写该 CSV `res://` 路径的测试（含穿透 helper）。
  - **既有 CSV `mode=="full"`**：同三轨结构，只是第 2 轨搜索词换成第 8.3 节 `full` 全表名字集合（第一轨读表记录与第三轨路径测试不变）。
  - **CSV 轨不并 `input_files` 含该 CSV 的记录集合**：即使某记录 `input_files` 含该 CSV，CSV 选测轨本身也只走上述 D17 三轨（不拿 `input_files` 另拉一轨记录），避免把窄搜稀释成全表；同时 B05a 已从 `collect_record_inputs` 移除 `_csv_content_rels` 全表 CSV 窄口径（`input_files` 现只含该测试 `csv_reads` 读表记录里的 CSV），写回 `input_files` 只给本轮实际重跑记录更新。

- **CSV 新增三情况（范围 8 / D17）**：
  1. **无人引用**：第 1 跳 `query_consumers` 消费者列表为空（无文件含该 CSV 的 `res://` 路径字面量）→ **空贡献**（不选任何测试，`instrument_targets` 也不含 CSV；声明轨若另有声明仍按 D7 只增不减）。
  2. **被新代码读**：第 1 跳非 `gut_test` `.gd` 代码消费者 `code_rels`（归一 rel）中存在分类为 `prod_new`（盘上存在的新增生产 `.gd`）者 → **按新增 `.gd` 规则处理**：并入 `prod_new` 全部测试（全部 GUT ∪ 全部 Gherkin `.feature`，`static`）；插桩差集仍只含本次 `changed_files` 里分类为 `prod_changed`/`prod_new` 且盘上存在的生产 `.gd`，绝不含 `.csv`。
  3. **被已有代码读**（第 1 跳有消费者但 `code_rels` 中无 `prod_new` 代码）：对 `D_csv = code_rels` 各代码文件并入其 `lines` 覆盖记录脚本（`record`）与穿透 `gut_test` 消费者（`static`，`include_static=True` 时），再并入 `rel` 第 1 跳直引 `gut_test` 路径测试（`static`）——即「直接写路径代码的记录测试 ∪ 直接写路径测试」。

### 8.5 `ledger_csv` 公开原语签名与 `csv_reads.json` 契约

- 解析/快照/diff（全部纯函数、零文件 IO）：
  - `parse_line(line: str) -> list[str]`：与 KOL `CsvParser.parse_line` 逐字符等价（双引号 `"` 切换 `in_quotes`、引号内 `""` 转义为单个 `"`、`in_quotes` 外的 `,` 切格、每格首尾 `strip()`；未闭合引号到行尾照常输出剩余字段；空串 `""` 返回 `[""]`）。
  - `parse_csv_text(text: str) -> {"headers": [...], "rows": [[...]], "row_count": int}`：`\r\n` 归一为 `\n`，跳过全空白行，首非空行作表头；空文本 `headers=[]`、`rows=[]`。
  - `csv_snapshot_of(table: dict) -> {"header", "row_keys", "row_count", "row_sigs", "rows", "sha256"}`：`header` 列表、`row_keys` 行序首列值列表、`row_count` 行数、`row_sigs`（`{row_key: [各格 sha256 hex]}`）、`rows`（无损格值列表供 diff）、`sha256`（`header`+`rows` 规范化 JSON 的 sha256）。
  - `diff_tables(old_table, new_table)` / `diff_csv(old_text, new_text)` / `diff_snapshot(snapshot, new_text)`：三入口共用 `diff_tables` 同一 diff 实现，返回键见第 8.2 节。
- 搜索与匹配：`pascal_to_snake`、`snake_to_pascal`、`column_name_variants`、`search_terms_for_diff`、`code_matches_terms`、`code_files_matching_terms` 签名与语义见第 8.3 节。
- 存储入口（文件 `.qa-cache/ledger-v1/csv_reads.json`，锁文件 `csv_reads.json.lock`）：
  - `csv_reads_path(project_root) -> Path`。
  - `load_csv_reads(project_root) -> dict`：文件不存在返回 `{"schema_version": "gqt-ledger-csv-reads/1", "by_script": {}, "tables": {}}`；存在时解析 JSON 并校验 `schema_version == "gqt-ledger-csv-reads/1"` 且 `by_script`/`tables` 均为 dict——非法 JSON 或 schema 抛 **`MapContractError`**（不静默降级为空表）。
  - 落盘 JSON 结构：
    - `by_script`：`{script_rel: {csv_rel: {"rows": [排序去重物理行号 int], "row_keys": [排序去重行标识 str], "csv_sha256": "<盘上 CSV 文件 sha256，缺席为 ''>", "header": [...]}}}`（键为剥 `res://` 的脚本仓相对 `rel`；`csv_sha256`/`header` 取合并时盘上该 CSV 现值）。
    - `tables`：`{csv_rel: <csv_snapshot_of 结构且 "sha256" 为盘上文件字节 sha256>}`，供下次 diff 的旧表快照。
  - `merge_csv_reads(project_root, entries, sha_cache=None, *, tables=None, replace_scripts=None, timeout_s=30.0, remove_csv_rels=None) -> dict`：
    - `entries` 为 JSONL 字典序列，每条取 `script`（缺则取 `identity` 的 `::` 前段，剥 `res://`）与 `table`（剥 `res://`）；非 dict 或 `script`/`table` 任一为空串的条目直接跳过不写入；`line` 非 `None` 计入 `rows`，非空 `row_key` 计入 `row_keys`。
    - `replace_scripts` 中的脚本（剥 `res://`）先从 `by_script` 移除；随后把本批 `agg` 中出现的脚本聚合项写入（覆盖该脚本旧读表集）；未点名的其它脚本项保留。`remove_csv_rels`（可选，剥 `res://`）列出要删除的 CSV rel，在合并末尾从所有 `by_script[s]` 子表与 `tables` 快照中摘除（供删 CSV 清理）。
    - `tables` 快照：先按本批涉及的 CSV 用当前盘上文件自动更新快照（锁外预读文件字节与解析），再把显式参数 `tables` 中的项覆盖写入（显式快照优先）。
    - 并发与原子写：锁外聚合与文件快照计算，短锁（独立 `csv_reads.json.lock` 上 `fcntl.flock(LOCK_EX|LOCK_NB)` 轮询，间隔 `0.01s`）内重读 `csv_reads.json`、合并、`mkstemp` 同目录临时文件 + `fsync` + `os.replace` 原子替换。锁竞争 `EACCES`/`EAGAIN`/`EWOULDBLOCK` 到 `timeout_s` 超时抛 **`MapLockWaitTimeoutError`**（`MapContractError` 子类，带 `cap_s`/`source`）；非锁竞争 IO 错误**立即原样上抛**（不改抛锁超时）；`finally` 解锁与关闭句柄绝不掩盖主异常。返回落盘后的完整字典。`sha_cache` 为兼容保留参数（当前在锁外批量读盘，每 CSV 每轮最多读 1 次）。
  - `tests_reading_csv(project_root, csv_rel, row_keys=None, *, csv_reads=None) -> set[str]`：返回读过 `csv_rel`（`csv_rel` 剥 `res://` 比较）的测试脚本 `res://` 路径集合；`row_keys=None` 不过滤行，`row_keys` 给定集合/列表（含空列表 → 交集为空返回空集）时要求该脚本 `row_keys` 与给定 `row_keys` 交集非空。`csv_reads=None`（缺省）时调 `load_csv_reads(project_root)` 读磁盘，向后兼容全部既有调用；显式传入 `csv_reads` 内存文档时直接在该文档上过滤、**不读盘不写盘**。过滤逻辑在内部纯函数单源复用；`ledger_select` CSV 读表记录轨恒传 `_csv_reads_doc(ctx)`，因此传入 `csv_reads=` 时快照 diff、`_csv_is_new` 与读表记录轨使用**同一份内存视图**，未传时也共用同一份经 ctx 缓存的磁盘加载文档（选测只读）。
  - **写入边界与 D7**：只有 `merge_csv_reads` 写 `.qa-cache/ledger-v1/csv_reads.json` 与其 `.lock`；其余 `ledger_csv` 函数零写盘。读表日志只供选测与 B05 CSV 输入超集，**绝不进入探针记录 `lines` 覆盖行集或 CRAP/变异覆盖分子**（D7 覆盖轨只认探针实测）。

## 9. §SPEC-009 扰动回放脚本契约（B06b）

- **判据原命令**：`PYTHONPATH="$PWD/src" python3 tests/integration/check_see1794_perturbation_replay.py --project-root <KOL 隔离副本>`（薄 CLI 包装 `tests/integration/check_see1794_perturbation_replay.py`；纯逻辑核心在 `attrmap/ledger_perturb.py`，单测 `tests/unit/test_see1807_perturb_script_core.py`）。**不带辅助参数的原命令完整跑全部 13 项**（`mode="full_13"`，只有 `items_count == 13` 且全过且恢复全成功才 `rc=0`）。
- **13 项锚点表**：单源常量 `ledger_perturb.PERTURBATIONS`（`index` 1～13，`mode` ∈ `replace`/`append`/`copy_new`，`file`（传给 `select_tests` 的改动文件）、`anchor_file`、`old`、`new`、`title`），脚本 JSON 报告 `anchor_table` 原样披露。第 5 项（追加行）的 `old` 锚点为基线末行文本 `base_click_value,1.0,基础点击值（现行取值原样迁入）`（恰命中 1 次），并额外要求原文件以 `\n` 结尾且 `probe_new_key` 原本不在表中，变换为 `text + "probe_new_key,5,probe row\n"`。第 13 项 `copy_new` 从 `like_heart.tscn` 复制并把 `[node name="LikeHeart"` 改为 `[node name="LikeHeartV2"`、剥去 `[gd_scene ...]` 行上的 ` uid="..."` 属性写入 `like_heart_v2.tscn`；基线要求目标文件及 `.uid` 不存在。
- **预检顺序与退出码**：① 路径守卫复用 `ledger_replay.validate_isolated_project_root`（非 `/tmp` `resolve` 路径、含 `.git`、无 `project.godot` → exit `2`，`failure_reason="path_guard_rejected"`；参数错误、`--run-timeout < 1`、`--ledger-timeout < 1` 或 `--only` 非法序号 → exit `2`）；② 锚点预检在任何全量运行前对全部 13 项核 `count(old) == 1` 及上述前提，失败立即 `ok=false`、`rc=1`（`anchor_uniqueness_failed`，报告含 `anchor_errors` 明细，一次全量都不跑）；③ 账本准备：`freshness_state` 已 `fresh` 则复用（`built_ledger=false`、`ledger_action="reused_fresh"`），否则调 `ledger_entry.refresh_ledger(root, files=None, timeout_s=--ledger-timeout, renew_budget_s=None)` 原生闭环建账（`built_ledger=true`），建账异常或复检不 fresh → `rc=1`。
- **每项执行与恢复**：初始 fresh 账本后先把 `.qa-cache/ledger-v1` 整目录普通文件复制为私有快照。每项：`restore_baseline_state` 恢复基线字节与 `ledger-v1` 快照（删除新增文件及其 `.uid`）→ 跑基线全量 → `build_perturbation_contents` 施加该项扰动（`replace` 单点替换、`append` 末尾追加、`copy_new` 写新文件）→ `ledger_entry.select_tests(root, [spec["file"]])` 选测 → 跑扰动后全量 → `compute_new_red_scripts = sorted(perturbed_failed - baseline_failed)` → `evaluate_coverage` 断言 `set(selected_scripts) ⊇ set(new_red_scripts)`；`finally` 再次 `restore_baseline_state` 并逐字节核验（`restored_ok`），跑完全部项后副本处于恢复后的基线状态。
- **全量运行方式与失败脚本提取（B06b 真机实测后按 §SPEC-012 全量同口径定稿）**：每次跑**单进程全量 GUT** `godot --headless --path <project_root> -s res://addons/gut/gut_cmdln.gd -gexit`（`subprocess.run` 参数列表，无 shell、无 heredoc，`--run-timeout` 默认 900s），每次为 Python `subprocess` 环境变量字典配 `/tmp` 项目根外部的独立临时隔离目录作 `HOME`/`XDG_*`/`TMPDIR`/`GODOT_MCP_HOME`（弹出 `GQT_CSV_READ_LOG`），`finally` 删除临时目录。结果用 gqt 单源 `gutexec.parse` 解析（`parse_gut_totals`/`parse_failures_with_scripts`/`executed_script_headers`）：`tests_ran`/`pass_count`/`fail_count` 取权威 `Totals` 块；`executed_scripts` 取运行流 `res://` 脚本头；`failed_scripts` 取运行流中具体脚本头归属的失败对（Run Summary 通配 `*` 在同名具体归属在场时去重让位，`D2` 口径）；无具体脚本归属的失败名归 `unattributed_tests`。基线有红（`rc!=0`）正常。报告 `runner_mode="cold_single_process_gut_cmdln"`、`full_gut_command` 如实记录该命令。（说明：曾用 `gut run --jobs 3` 多片常驻会话试跑，实测多片路由到 `resident` 会话后基线出现 7 个无 `script` 归属失败且 `tests_ran` 从全量 4197 掉到 3993/扰动后掉到 1963～3293、失败对 `failing_pairs` 为空，不满足「跑全量」口径，故改为与 §SPEC-012 完全同口径的单进程全量直跑，实测 ~85s/次更快且全量。）`jobs` 死参已删除。
- **防假绿与覆盖判定语义**：
  - 「无执行证据或空集判失败（`rc=1`）」指全量执行证据为空/异常：`tests_ran` 非正整数、`executed_scripts` 空集、任一片 `status` 属于 `timeout`/`launch_error`/`not_run`/`run_error`/`gate_wait_timeout`（记入 `infra_errors`），或 `gut run` 非零退出但无任何失败脚本归属与失败测试名（`apply_gut_run_rc_guard` 撤销 `has_evidence`）。命中时该项 `ok=false`（`baseline_run_no_evidence_or_infra_error` 或 `perturbed_run_no_evidence_or_infra_error`），整体 `rc=1`。
  - `new_red_scripts` 本身允许为空集：Spec 第 8 项备注「该次实测无测试变红」与第 12/13 项「新增变红为 0」都要求无新增红时在执行证据充分下判通过（`covered=true`）；脚本数量 `selected_count`/`new_red_count` 只记录不作门槛。
  - 选测漏项：`missing_scripts = new_red_scripts - selected_scripts` 非空 → `covered=false`、`ok=false`（`selected_scripts_miss_new_red_scripts`），逐项在 `items[].missing_scripts` 列出。
  - 无脚本归属的新增失败测试：`perturbed` 中 `unattributed_tests`（`failures[]` 只有 `test` 无 `script`）减去基线 `unattributed_tests` 非空时（`unattributed_new_failed_tests`），因无法证明选测覆盖其脚本而 fail-loud 判 `ok=false`、`rc=1`（`new_failed_tests_without_script_attribution`）。
- **报告与写入边界**：stdout 恒为完整 JSON（与 `--out` 落盘一致，默认写 `<副本>/.qa-cache/see1807_perturbation_replay_report.json`）。顶层键含 `script_name="see1794_perturbation_replay"`（不用 `tool` 键避开 `TOOL_LITERAL` 门）、`ok`、`built_ledger`、`ledger_action`、`ledger_snapshot`（`files_count`）、`anchors_ok`、`anchor_table`、`mode`（`full_13`/`subset`）、`requested_indices`、`items_count`、`items_ok`、`items_failed`、`runner_mode`、`full_gut_command`、`totals`（`selected_sum`/`new_red_sum`/`missing_sum`）、`total_elapsed_s`、`judgement_semantics`。每项 `items[]` 含 `index`/`title`/`file`/`changed_files`/`mode`/`baseline_failed_scripts`/`perturbed_failed_scripts`/`new_red_scripts`/`selected_scripts`/`covered`/`missing_scripts`/`covered_scripts`/`ok`/`restored_ok` 及各 count 与 `baseline_run`/`perturbed_run` 摘要。CLI 脚本只用 `subprocess.run` 参数列表跑单进程全量 GUT（无 shell、无 heredoc；其他调用为进程内 Python API）；写盘仅限 `/tmp` 副本的扰动目标文件、基线恢复、闭环建账/续新的账本写入与 `--out` 报告 JSON。辅助旗标：`--only <逗号序号>`（子集自验，`mode="subset"`，仍预检全 13 锚点）、`--run-timeout`（单次全量超时，默认 900）、`--ledger-timeout`（默认 5400）、`--out`。

## B06d-2：选测只读上下文与文件摘要缓存（`attrmap/ledger_cache.py`）

- **选测只读上下文**：`build_select_context(project_root)` 装载一次静态索引（`gdself.build_index`）、记录集、生产全集、声明依赖与环境子键缓存，返回 `"schema": "gqt-select-context/2"` 字典；调用方**显式持有**并经 `select_tests_for_changes(..., context=...)` 传入（`include_expired_unfilled=False` 供批量回放省略全库 `expired_unfilled`，`scripts`/`sources` 不变）。**失效判定覆盖静态索引读取的全部来源**（K1；N1～N3 窄修后口径）：① heads.json 版本摘要（sha256）；② `decl_deps.json` **单独成通道**——独立记「是否存在、`mtime_ns`、大小」，**不混进与扫描结果比较的那张表**，从无到有、从有到无、内容变化都判失效（N1）；③ 全部 `.gd`/`.tscn`/`.tres`（含测试脚本与场景资源）的 `mtime_ns`/大小逐文件表（新增与删除由逐文件表的键增删发现）、根文件 `project.godot`、`.gutconfig.json` 与**范围规则 `.gqt-scope.json`**（N3：新增/删除/内容变化都失效）；④ 目录 `mtime_ns` 表——只是**额外的保守信号**（任何目录 mtime 变化都保守判失效）。扫描口径与 `gdself` 索引一致：后缀 casefold、点开头目录整段不扫、文件符号链接照读（L4）。失效判定本身是一次全树 `os.walk` 重扫比对（不重算任何哈希），成本随树大小线性、远低于重建；任何一条变化即失效，失效后**自动重建**（契约择一：不具名拒绝）。构建时 heads 与记录读取窗口前后各取一次摘要，窗口内被写即重读（L5）。上下文内部摘要缓存为 `ShaCache`。上下文不做成模块级全局缓存。不传 `context` 的默认调用路径签名与结果逐项不变。
- **环境子键缓存的已知边界（L8）**：上下文内的 `provider_cache` 是普通字典，在**上下文生命周期内不失效**；`addons/gut/plugin.cfg` 等环境子键输入文件的变化不在失效判定范围（`.gqt-scope.json` 已在 ③ 内）。依赖环境子键输入变化的调用方应丢弃并重建上下文，不得复用旧上下文跨该类变化选测。
- **文件摘要缓存 `ShaCache`**：duck-type 满足既有 `sha_cache: dict` 读写协议（`rel in cache`/`cache[rel]`/`cache[rel]=sha`），按文件 `mtime_ns`+大小判跨调用有效：未变复用摘要；大小或 `mtime_ns` 变化（含同一秒内仅纳秒不同）即失效重算；缺失文件以 `MISSING` 哨兵登记并在文件出现时失效。**读摘要收进 `digest(rel)`**（K5/L2）：读前、读后各取一次状态，不一致不登记——「读内容到登记之间被改写仍把旧摘要钉在新状态上」的窗口关闭，`collect_input_digests` 等经 `digest()` 读取的路径受此强保证；直写 `cache[rel]=sha` 保留登记前后双取的 best-effort 路径。**已知边界：大小与 `mtime_ns` 均不变的内容变化不在检测范围**。**键形态边界（L7）**：只接受文件路径（str）键，不接受 `ledger_key.production_content_rels` 的 `("__content_rels__",)` 元组伪键——带 `ShaCache` 的对象不得传入会写伪键的路径（如 `collect_record_inputs`/`production_content_rels`），否则 `__setitem__` 直接 `TypeError`（fail-loud 不静默）。plain-dict 缓存行为不变（同批内一次求值单次查盘，S1）。
