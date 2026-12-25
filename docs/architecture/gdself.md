# 静态索引 `gdself`（架构现状）

> **源码边界**：`src/godot_qa_toolkit/gdself.py`、`src/godot_qa_toolkit/gdscan.py`
> **关联契约**：[measure-run.md](../contracts/measure-run.md) §6（增量失效面）、[measure-map.md](../contracts/measure-map.md)（变更车道与测试车道的成员资格）；`mutation/gdself_stats.py` 的 deferred 登记见[契约入口](../contract.md) §3
> **关联决策**：[ADR-0028](../adr/0028-gdself-full-path-sources-unindexed-targets-query-targets.md)；落点见[文档索引](../README.md)
> **核对基准**：2026-12-25，源码 `6dfc53a0`。本文只写此刻为真的结构，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：全项目扫描一次，在内存里建「哪个文件写了哪些路径、提到了哪些名字」的索引；在索引上回答两个方向的问题：谁引用了某个目标（`query_consumers`），某个源引用了哪些目标（`query_targets`）。
- **不负责**：运行时覆盖真值（归归属地图；这里的边只说明代码字面上写了引用，不说明测试跑没跑到）；续新时选哪些测试（归 `map_decision.py` 与 `attrmap/`，本模块只提供静态直连候选）；GDScript 扫描原语（归 `gdscan.py`）；单个脚本是否 GUT 会当测试执行的判据（归 `gutexec/face.py` 的 `is_gut_executed`）；落盘缓存（索引只在内存里，每次调用现场构建）。

## 2. 结构与数据流

```mermaid
flowchart LR
  GD[".gd"] --> SCAN["gdscan：剥注释、取字符串字面量区间、<br/>列 0 常量声明、load 调用点"]
  ASSET[".tscn / .tres"] --> IDX
  PG["project.godot 的 autoload 段"] --> IDX
  GC[".gutconfig.json"] --> FACE["gutexec.face.is_gut_executed"]
  SCOPE[".gqt-scope.json 的 tests.exclude"] --> FACE
  SCAN --> IDX["build_index：files 每项含 lits、const_paths、<br/>dyn_dirs、词表、class_name、gut_test"]
  FACE --> IDX
  IDX --> QC["query_consumers：目标到消费者的闭包"]
  IDX --> QT["query_targets：源到目标"]
  QC --> MD["map_decision.py"]
  QC --> STATS["mutation/gdself_stats.py（未接线）"]
  QT --> T["tests/"]
  QT --> LK["attrmap/ledger_key.py（输入超集 BFS）"]
```

读图：`build_index` 读全部 `.gd`、`.tscn`、`.tres` 与三个配置文件，产出 `files`（键是 casefold 的 `res://<相对路径>`），另有 `autoloads`、`uid_literals`、`build_elapsed_s`。`query_consumers` 从目标出发逐跳找消费者，`map_decision.py` 用它取静态直连候选；`query_targets` 是反方向，`src/` 内由 `attrmap/ledger_key.py` 的输入超集 BFS 调用（也被测试直调）。

### 2.1 收录范围

- 后缀：`.gd`、`.tscn`、`.tres`（`gdscan.SOURCE_SUFFIXES`）。
- 排除：`.git`、`.qa-cache`、`.godot` 在任何层级都排除（`gdscan.EXCLUDED_SCAN_DIRS`）；任一目录段以 `.` 开头的文件也不收录（`gdscan.has_dot_dir`）。以 `.` 开头的文件名本身不算目录段，照常收录。
- 后缀与 `.git`、`.qa-cache`、`.godot` 的排除来自 `gdscan.iter_project_sources`；点开头目录的排除是 `build_index` 自己加的。`gdstatic`、`channel_router` 等同样调用 `iter_project_sources` 的模块按原口径枚举。

### 2.2 每个文件记什么

| 字段 | `.gd` | `.tscn` / `.tres` |
|---|---|---|
| `res`、`kind`、`stem` | 原始大小写的 `res://` 路径、`gd`、casefold 的文件名主干 | 同左，`kind` 为 `asset` |
| `class_name` | 顶层 `class_name`，没有则 `None` | `None` |
| `autoload` | 该文件是 Autoload 目标时为节点名，否则 `None` | 同左 |
| `gut_test` | `is_gut_executed` 的结果：GUT 会当测试执行的脚本 | 非 `.gd` 恒为 `False` |
| `lits` | casefold 的路径列表：注释之外全部以 `res://` 开头、不含 `%` 的字符串字面量（单双引号都算），再并上 `load` / `preload` 调用点里其余的字符串直参（如 `user://…`） | 含 `ext_resource` 的行里全部以 `res://` 开头的 `path=` 值 |
| `const_paths` | `load(常量名)` 解析出的 `res://` 路径 | 空列表 |
| `dyn_dirs` | 含 `%` 的 load 实参的前缀目录 | 空列表 |
| `words_raw`、`words_stripped`、`words_fold` | 原始文本的标识符；剥掉注释与字符串后的标识符；后者的 casefold | 空集 |

常量表只收列 0 的 `const 名字 = 单个字符串字面量`（`:=`、`=`、`: 类型 =` 三种写法都认，类型只认单个标识符）。解析出的路径同时进 `lits`。以 `/` 结尾的目录形字面量进 `lits`，但不匹配任何文件。

### 2.3 反查：`query_consumers`

`query_consumers(project_root, target_res_path, tests_dir, max_depth=2, hub_fanout=20, index=None)` 返回 `{target, consumers, unresolved}`。`tests_dir` 不参与计算。

| 项 | 内容 |
|---|---|
| `target` | 目标的原始大小写路径；目标不在索引时是 casefold 的键 |
| `consumers[]` | 每项 `{res, kind, depth, sources}` |
| `unresolved` | `{reason, hub_truncated, dynamic_hits, uid_literals}` |

目标与闭包节点的身份是 `{path, stem, class_name, autoload}`。目标不在索引时只有 `path`，其余为 `None`，静态来源里只剩 `path` 可能命中。

| 来源取值（`sources`） | 命中条件 |
|---|---|
| `path` | 目标的 casefold 路径在该文件的 `lits` 里 |
| `const` | 目标的 casefold 路径在该文件的 `const_paths` 里；这时 `path` 也同时命中 |
| `class_name` | 目标的 `class_name` 作为标识符出现在剥掉注释与字符串的代码里，区分大小写 |
| `stem` | 目标的 `stem` 出现在 casefold 的标识符里 |
| `autoload` | 目标的 Autoload 节点名作为原始文本里的词出现，字符串里的也算 |
| `dynamic` | 以上都没命中，且目标路径落在该文件某个 `dyn_dirs` 前缀目录下 |

闭包逐跳展开：

- 每一跳取「身份命中、且还没访问过」的文件。
- 某个节点的一跳消费者多于 `hub_fanout` 个时，这一跳的命中全部保留，但都不向下一跳展开，`hub_truncated` 计数。
- `gut_test` 为真的脚本是终端，不展开；其余命中进入下一跳，直到深度达到 `max_depth` 或没有可展开的节点。

`unresolved.reason` 只在零消费者时不是 `None`，按下表自上而下取第一个成立的：

| 取值 | 条件 |
|---|---|
| `hub_truncated` | 有节点因扇出截断没有展开 |
| `dynamic_dir` | 有动态目录兜底命中 |
| `unindexed_target` | 目标不在索引里：未收录的后缀、已删除的文件、点开头目录下的文件 |
| `uid_literal` | 项目里有 `load("uid://…")` 形式的字面量，且目标是 `.gd` |
| `no_tests` | 以上都不成立 |

### 2.4 正查：`query_targets`

`query_targets(project_root, source_res_path, index=None)` 返回 `{source, targets, unresolved}`。`targets` 每项 `{res, kind, indexed, sources}`，按 `res` 排序，不含源自身。

| 目标 | 怎么得到 | `indexed` / `kind` |
|---|---|---|
| 索引内的文件 | 身份命中（上表六种来源，含动态目录兜底），是 `query_consumers` 第 1 跳的转置 | `True` / `gd` 或 `asset` |
| 索引外的路径 | 源的 `lits` 里不在索引中的 `res://` 路径 | `False` / `None` |

源不在索引里（未收录的后缀或已删除）时 `targets` 为空列表，`unresolved.reason` 为 `unindexed_source`；源在索引里时 `reason` 为 `None`，即使 `targets` 为空。`.tscn`、`.tres` 作源时返回它全部 `ext_resource` 指向的文件，挂载脚本与贴图、材质等资源都在内。

## 3. 依赖与红线

| 模块 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| `gdself.py` | 模块级：`gdscan`。函数内延迟：`gutexec.face`（`gutconfig_face`、`is_gut_executed`）、`measurement.classify`（`tests_exclude_entries`） | 反向 import 两个消费方 `mutation/gdself_stats`、`map_decision`（各成一个两节点环，两端域标签不同） | `python3 tests/arch/see1771_scc/graph_scan.py --out <临时路径>`：`gdself.py` 的出边恰为 `gdscan.py`、`gutexec/face.py`、`measurement/classify.py` 三条；成环由 `tests/unit/test_see1771_scc_guard.py` 的真树用例判红 |
| `gdscan.py` | 零包内依赖 | 包内任何其它模块 | 同上扫描的零出边清单，登记在 [module-map.md](module-map.md) §2.1 |

闭包终端判据只有一处定义：`gutexec.face.is_gut_executed`，`gdself.build_index` 与 `map_decision.classify_changes` 都调它。终端行为由 `tests/unit/test_see1794_gdself_terminal.py` 钉住。

点开头目录的排除只在 `gdself` 生效：`gdscan.iter_project_sources` 与 `gdscan.EXCLUDED_SCAN_DIRS` 的口径不变（守卫 `tests/unit/test_see1772_scan_parity.py`、`tests/unit/test_see1794_gdself_terminal.py::TestDotDirExclusion`、`tests/unit/test_see1804_gdself_harden.py::TestDotFileStillIndexed`）。

未索引目标只按路径匹配，不为它合成 `stem`、`class_name`、`autoload` 身份（守卫 `tests/unit/test_see1794_gdself_unindexed.py::TestUnindexedTargetByPath`）。

消费方：

| 消费方 | 用到什么 | 取走什么 |
|---|---|---|
| `map_decision.py` | 延迟导入 `build_index`、`query_consumers` | `_static_candidates` 取深度为 1 且在 `res://tests/` 下的脚本名；`_content_changed_rerun` 与 `_content_feature_keys` 取任意深度的生产 `.gd` 消费者 |
| `mutation/gdself_stats.py` | 模块级导入 `build_index`、`query_consumers` | 零命中目标的消费者闭包统计；模块未接线 |

## 4. 关键状态与副作用

| 读写目标 | 操作 | 说明 |
|---|---|---|
| 全部 `.gd`、`.tscn`、`.tres` | 只读 | `build_index` 期间逐个读入，不写任何文件 |
| `project.godot` | 只读 | 取 Autoload 节点名到路径的映射 |
| `.gutconfig.json` | 只读 | 缺失或不可解析时按 `dirs` 为空处理，走零配置默认判据 |
| `.gqt-scope.json` | 只读 | 结构非法时 `build_index` 抛 `ScopeError`，与 `map_decision.classify_changes` 一致 |

索引不落盘，没有失效规则；调用方要复用就自己持有 `build_index` 的返回值并经 `index=` 传入。

## 5. 已知限制

出处为 SEE-1804 的缺陷登记与实施计划。前四条是已登记、披露不修的缺陷（LOW-2 到 LOW-5），其余是已确认的设计边界。

- **常量表在只剥注释的文本上匹配**：三重引号字符串里顶格写的 `const` 行会被当成常量声明（LOW-2）。
- **`load(名字)` 只查列 0 常量表**：名字与局部变量同名时按常量值解析（LOW-3）。
- **类型标注只认单个标识符**：带命名空间的写法不进 `const_paths`，右侧字面量仍按路径字面量进 `lits`（LOW-4）。
- **空串常量**：常量值本身是空串又被 `load(常量名)` 加载时，空串进 `lits`；它不匹配任何路径（LOW-5）。
- **常量表达式不求值，跨文件常量不解析**：`const P := DIR + "x.gd"`、`Other.CONST` 这类写法不产生路径边。
- **运行时路径不可见**：`load(常量目录 + 变量)`、`load(成员.属性)`、`load(局部变量)` 不产生路径边，只有含 `%` 的字面量进 `dyn_dirs`。
- **已删除的 `.gd` 只能按路径查**：只靠 `class_name`、`stem`、Autoload 名被引用的文件，删除后查不到引用方；按身份查已删文件需要账本里的文件身份表，不在本模块。
- **热门节点不展开**：一跳消费者多于 `hub_fanout` 的节点，它的消费者里的 helper、mock 不会展开，「穿透 helper 链」对这类节点不成立。
- **`uid_literal` 是项目级判断**：项目里只要有一处 `load("uid://…")`，零消费者的 `.gd` 目标都报这个原因。
