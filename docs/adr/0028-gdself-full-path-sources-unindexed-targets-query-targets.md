# ADR-0028：gdself 按完整路径字面量建边，未索引目标按路径可查，并提供正向查询

- **状态**：Accepted（Owner 裁决 2026-12-23「这三条都可以做」，2026-12-24 随 SEE-1794《定案总计划》D1 定稿并授权实施；实现口径由 Leader 2026-12-24 复核确认）
- **日期**：2026-12-24
- **关联**：SEE-1804（SEE-1794《定案总计划》第 1 块）、PR #136；现行结构见 [gdself.md](../architecture/gdself.md)；对增量失效面的影响见 [measure-run.md](../contracts/measure-run.md) §6

## 背景

`gdself` 是纯内存的静态索引，给地图续新提供「静态直连消费者」候选。SEE-1804 动工前在 KOL（`3dd24d73`，工具基线 `17d89ef1`）上实测：

- 路径边只认 `load` / `preload` 括号里的双引号字面量。`autoload/player_session.gd` 用 8 个列 0 常量加载 8 个脚本，一条边都没进索引；生产目录里这类 `load(常量名)` 共 15 处。
- 目标不在索引里时直接返回空消费者，原因报 `no_tests`。`resources/economy/DT_Economy.csv` 有 3 个真实引用方，查到 0 个；把 `systems/player/command_registry.gd`（在盘时 30 个消费者）、`scenes/ui/pause_menu/pause_menu.gd`（2 个）从索引里摘掉来模拟删除，结果都是空。
- 只有反查（谁引用了它），没有正查（它引用了谁）。
- 闭包走到 `res://tests/` 下的任何文件就停，GUT 并不执行的 helper、mock 也被当成终点。
- 点开头目录下的文件照常进索引。

## 决策

Owner 裁决是《定案总计划》D1 的三条扩展。每条下的实现口径出自 SEE-1804 实施计划第 9 节的 Leader 复核，不是 Owner 裁决。

1. **完整路径字面量进索引**（D1 第一条）。
   - `.gd` 的路径边取注释之外全部以 `res://` 开头、不含 `%` 的字符串字面量，单双引号都认，不限于 `load` 括号内。
   - 每个文件建列 0 的常量字符串表，`load(常量名)` 取常量值；解析出的路径带 `const` 来源。常量值是表达式时不求值。
   - `.tscn`、`.tres` 收全部 `ext_resource` 的 `res://` 路径，不限 `.gd`。
2. **未索引目标按路径可查**（D1 第二条）。
   - 目标不在索引里时身份只剩路径，按路径精确匹配，查到的消费者照常向下一跳展开。
   - 零消费者时区分原因：目标不在索引报 `unindexed_target`，在索引里而无人引用才报 `no_tests`。
   - 索引不收录任一目录段以点开头的文件。这条排除只在 `gdself` 生效，`gdscan` 的共用枚举不动。
3. **新增正向查询 `query_targets`**（D1 第三条）：给定源文件，返回它引用的目标及来源，与 `query_consumers` 的第 1 跳互为转置；`.tscn` 作源时返回挂载的脚本与资源。

同批交付的配套改动：闭包终点从「`res://tests/` 下的文件」改为「GUT 会当测试执行的脚本」。出处是《定案总计划》D5「穿透 helper 链，停在可执行测试」的能力部分，选测规则本身归 SEE-1807。判据函数自 `map_decision` 原样搬到 `gutexec/face.py`，成为公开的 `is_gut_executed`，两处共用一份定义；闭包深度与扇出截断的默认值不变。

## 备选方案与否决理由

- **只展开常量表，不放宽字符串通道**：否决。`FileAccess.open` 的实参、字典值、场景路径这些引用不经过 `load`，只补常量表仍看不到 `DT_Economy.csv` 的引用方。
- **对常量表达式求值**（`DIR + "x.gd"`）：否决。定案写的是「完整路径」，KOL 生产目录里由常量拼接出的 `res://` 路径是 0 处。
- **未索引目标仍返回空，由调用方各自判断**：否决。调用方分不出「查不了」和「没人引用」，删除生产文件时的静态候选恒为空。
- **把点开头目录的排除下沉到 `gdscan.iter_project_sources`**：否决。它是 `gdstatic`、`channel_router` 的共用枚举，下沉会连带改变它们的枚举结果。
- **`.tscn`、`.tres` 只收 `.gd`，其余资源另加字段**：否决。另加字段之后 `query_consumers` 仍查不到「谁引用了某张贴图」，正向查询也要两处取数。
- **闭包终点沿用 `tests/` 前缀**：否决。helper 与 mock 被当成终点，helper 链后面的测试查不到。

## 后果与代价

- **收益**（SEE-1804 QA 在 KOL `3dd24d73` 上实测）：`player_session.gd` 的 8 处常量加载全部解析并带 `const` 来源；`DT_Economy.csv` 查到 3 个引用方；模拟删除的 3 个生产 `.gd` 引用方均非空；全部生产 `.gd` 的第 1 跳测试候选，唯一测试数由 368 变为 370，没有目标丢失候选。
- **代价与约束**：
  - 续新的静态候选面变大：删除 `.gd`、修改 CSV 这类内容文件会选中直接写出路径的测试。本块合入到选测规则改造（SEE-1807）合入之间，这两类变更会多重跑这一批测试。
  - `addons/` 下的单引号 `load('res://…')` 进了索引，GUT 插件等节点多出一批路径边。
  - 已删除的 `.gd` 只能按路径查；只靠 `class_name`、stem、Autoload 名被引用的文件，删除后仍查不到。
  - 一跳消费者超过扇出上限的节点不展开，热门 helper 的链穿透不了。是否调整展开规则归 SEE-1807，尚未裁决。
  - 常量表与扫描的已知限制见 [gdself.md](../architecture/gdself.md)「已知限制」。
- **核对**：`tests/integration/check_see1794_gdself_kol.py --project-root <KOL 只读副本>` 在 KOL `3dd24d73` 的只读导出上实跑（2026-12-24），四项核对通过，零写入自证通过，退出码 0。
- **钉与文档**：`tests/unit/test_see1794_gdself_sources.py`、`test_see1794_gdself_unindexed.py`、`test_see1794_gdself_targets.py`、`test_see1794_gdself_terminal.py`、`test_see1804_gdself_harden.py`。
