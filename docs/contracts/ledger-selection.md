# 账本统一选测与插桩差集契约

> **CLI 入口**：无直接 CLI 子命令；统一经 Python 公开门面调用（B05 接入续新闭环后供账本续新消费）。
>
> **源码入口**：`attrmap/ledger_select.py`（唯一实体实现）；薄委托门面 `attrmap/ledger_entry.py`、`attrmap/map_read.py`、`attrmap/map_contract.py`、`attrmap/ledger_query.py`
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

### 2.2 `ledger_select.select_tests_for_changes(project_root, changed_files=None, *, include_declared=True, include_static=True, env_subkey_provider=None) -> dict`

返回四键：`scripts`、`expired_unfilled`、`sources`（与 `select_tests` 逐值相等）加 `instrument_targets`（`list[str]` 本轮插桩生产 `.gd` 差集，规则见第 5 节）。`select_tests` 只是该四键字典取前三键的薄封装。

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
| `csv`（B03 过渡） | D17 精确 CSV 规则在 B04（`ledger_csv`）落地；B03 暂并入 `input_files` 含该 CSV 的当前记录脚本（`record`）保底 |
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

因此：改老 `.gd` 只插改动 `.gd`；新增 `.gd` 只插新增 `.gd`（多个新增返回全部新增生产 `.gd`）；删 `.gd` 不含已删文件；测试改/增/删、helper/mock、纯 `.tscn`（即使挂新脚本触发全量选测，纯场景参数本身不贡献 `.gd` 插桩目标；若同一调用 `changed_files` 同时含新脚本 `.gd` 则含该新 `.gd`）、`.feature`、声明文件均不贡献插桩目标。

## 6. 错误出口与写入边界

- `decl_deps.json` 非法 JSON 或 schema 不符（`ledger_store.load_decl_deps` 校验）：任何 `select_tests` 入口抛 `MapContractError` fail-loud，不静默丢声明（P5）。
- `changed_files` 含项目根之外绝对路径：抛 `ValueError`。
- 账本 `object_missing` 等指针异常不由 `select_tests` 单独抛错（按 `current_records` 跳过缺对象，失配披露归 `records_state`）。
- **写入边界**：`ledger_select` 全部公开函数**只读零写盘**（不写 `.qa-cache/ledger-v1/`，不写 `decl_deps.json`，不读写 `attribution-map.json`，不拉起引擎）。`gdself` 索引、`sha_cache`、`provider_cache`、`rec_mm` 缓存全部挂在单次调用的局部上下文 dict 上，模块级只有不可变常量与函数映射表（E2 零新增可变状态）。

## 7. 依赖边界与后续批次切源点

- `ledger_select` 模块级仅 import 标准库与同域 `ledger_key`、`ledger_store`；严禁 import `ledger_query`、`map_contract`、`map_read`、`map_status`、`map_fresh`、`map_decision`、`ledger_projection`、`verdict_source`（模块级与函数内同禁）。`gdself`、`toolchain_face`、`map_facts` 仅函数内延迟取公开入口。
- 后续批次：B04 以 `ledger_csv` D17 规则替换 `_track_csv_interim` 的过渡 CSV 轨；B05 把 `ledger_gate.rerun_plan` 切到统一选测并接通 `ledger_renew` 账本原生闭环（写回记录、只插插桩差集文件、`records_state` 复检 fresh）。
