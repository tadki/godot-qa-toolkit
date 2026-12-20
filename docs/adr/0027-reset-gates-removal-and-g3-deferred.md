# ADR-0027：删除 reset_gates.py 模型模块，G3 静态重放门登记为 deferred 设计稿

- **状态**：Accepted（Owner 2026-12-19 批准处理全部结构治理项；盘点补充轮选项 1，SEE-1773 §SPEC-003 实施）
- **日期**：2026-12-21
- **关联**：SEE-1768 盘点（reset_gates 生产接线现状结论）、SEE-1773 §SPEC-003；重置门生产行为钉子见 [module-map.md](../architecture/module-map.md) 与 [mutation-pipeline.md](../architecture/mutation-pipeline.md)；deferred 登记格式见 [contract.md §3](../contract.md)

## 背景

`mutation/reset_gates.py`（SEE-1550 §SPEC-020 第一批 ②）把 R-C 重置协议门
体系落为引擎无关的纯模型：七类重置门（G1 static_hash / G2 reload_order /
G3 static_replay / G4 connection_fingerprint / G5 user_tree / G6 double_init
/ G7 closure_freshness）= 显式状态上的纯函数判定。docstring 自述「真实
worker 集成（后续批）消费同一组门函数」——该后续批从未落地，模块自合入起
生产零 importer，唯一消费方是只钉模型自身的
`tests/unit/test_see1550_reset_gates.py`。

SEE-1768 盘点补充轮对七门逐一对照真实常驻通道（worker-reset/1：
`gutexec/host_gd.py` + `gutexec/resident.py`，行号为盘点基准 `371fd597`
时点，机制以当前实现为准）：

| 门 | 常驻通道等价实现 | 对照结论 |
|---|---|---|
| G1 static_hash | host_gd.py 采集 + resident.py 判定 + 注入读回门 | 等价且更强 |
| G2 reload_order | host_gd.py 收账与 GUT 前置 + resident.py 两档处置 | 等价且更细（生产含 D-DVP 例外与 44 档 rc，模型没有） |
| G3 static_replay | 仅 parity 门（worker_channel.py）与周期 canary 事后实证兜底 | **无生产等价**——无逐成员静态值事前门 |
| G4 connection_fingerprint | host_gd.py + resident.py（锚定口径不同：首 mutant 腿 vs post-boot） | 等价 |
| G5 user_tree | host_gd.py 先复位再由 resident.py 验证 | 生产更强 |
| G6 double_init | 腿序 wipe→reload→GUT 固化于 host_gd.py 控制流 | 结构等价，无需计数门 |
| G7 closure_freshness | 成员缺失→rc=43→会话致命，并入 G2/G1 消费面 | 等价 |

生产行为另有独立钉子（与模型无关）：G1 hash 门致命语义由
`test_gutexec_resident_session_see1679.py` 的
`test_hash_gate_mismatch_is_session_fatal` 钉住；G4 连接指纹漂移与 G5
user:// 树漂移的会话致命语义由 `test_see1550_dw2_residual.py` 的
`test_connection_drift_is_session_fatal` /
`test_user_tree_drift_is_session_fatal` 钉住。`test_see1550_reset_gates.py`
的全部断言只落 reset_gates 模块自身，不触及任何生产面。

## 决策

1. **删除** `src/godot_qa_toolkit/mutation/reset_gates.py` 与其专用测试
   `tests/unit/test_see1550_reset_gates.py`（选项 1）。依据：五门生产等价
   或更强且各有生产钉子；G6 结构等价无需独立门；G3 是唯一无生产等价的
   门，而升级为事前门需宿主 worker 新增逐成员静态值回报字段，属行为变更
   需求（另行立项交 Owner/开发裁定），不是本轮结构重构可完成的面。
2. **G3 静态重放门登记为 deferred 设计稿**（本节即设计稿，代码可经 git
   历史恢复）：
   - 判定语义：重置完成后逐闭包成员断言 static 初始化器当前值 ==
     mutant 冷启动值；scrub 到原码（static 值回到原码初始化结果）即
     fire——检测 mutant 静态初始化器泄漏进重置后腿的 V5 污染向量。
   - 所需输入：逐成员 static 值对（重置后值、mutant 冷启动值）；模型中为
     `ResetProtocolModel.static_values` / `mutant_static_values`。
   - 未接线原因：生产通道无逐成员静态值回报字段；现有 parity 门与周期
     canary 是事后实证兜底，不构成事前门。
   - deferred 触发条件：宿主 worker 协议新增逐成员静态值回报字段且
     Owner 批准将 G3 升级为事前门（行为变更，另行立项）时，按本节语义
     实现；届时条目从 [contract.md §3](../contract.md) deferred 表移除。
3. **fsprobe.py 沿用 deferred 登记**（二选一裁决：不删除）：与
   `mutation/gdself_stats.py` 同批在 SEE-1463 §SPEC-004 已完整登记
   （[contract.md §3](../contract.md) deferred 表 + 模块 docstring 状态
   登记段），有独立测试 `test_fsprobe_see1405.py` 钉住模块行为，且
   SEE-1772 的 A6 落地已为其把 gutexec 的 Godot 路径解析结果转正为公开名。
   删除至接线时恢复的方案被否：恢复成本（重建模块 + 测试 + 公开名依赖
   关系）高于零消费代码的持续持有成本，且其 deferred 登记已把「读者不应
   预期其输出出现在任一报告」的误导面封住。SEE-1773 复核结论已写明于
   [contract.md §3](../contract.md)。

## 备选方案与否决理由

- **选项 2（登记 spec 化夹具，移出 src/ 或显式标注非生产面）**：否决——
  211 行零消费代码持续拉低棘轮/覆盖率统计面，且「语义单源」假象已被生产
  分叉证伪（D-DVP 例外、44 档 rc、首腿锚定、error_tracker 清空均为模型
  没有的生产语义）。
- **选项 3（完成接线）**：不成立——生产已在 Python 侧逐门执行同一判定，
  再套模型是纯重复；G3/G6 接线需宿主新增回报字段，属行为变更需求。

## 后果与代价

- **收益**：src/ 减少 211 行零消费模型代码与 189 行只钉副本的测试；门
  体系不再呈现「模型与实现双单源」的漂移面。
- **代价**：丢失门体系的模型化文档表达（git 可恢复）；G3 作为唯一无
  生产等价的重置门，在其升级立项前只以本设计稿形态存在。
- **文档同步**：[mutation-pipeline.md](../architecture/mutation-pipeline.md)
  执行模块表与测试钉表已同步移除 reset_gates 条目；
  [contract.md §3](../contract.md) deferred 表新增 G3 设计稿条目并写明
  fsprobe 复核结论。
