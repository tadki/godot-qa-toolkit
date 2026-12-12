# ADR-0016：mutation 与 measure run 共用 plan → prepare → run 三段式

- **状态**：Accepted
- **日期**：2026-11-22（提交 `77b4920`）；2026-12-11 补录
- **关联**：SEE-1615（§SPEC-PLANFIRST）；地图在准备阶段的续新见 ADR-0010

## 背景

mutation 与 measure run 跑之前，有一串可以静态发现的前置问题：autoload 目标、测试的 preload、Godot 二进制、GUT addon、地图状态。过去这些问题要等到跑到一半才暴露，调用方盲跑十几分钟之后拿到一个 `run_error`，还要自己猜是哪一项没就绪。

## 决策

两个命令共用同一条单向流。

- **plan 是只读的静态穷查**，有硬预算（不超过 10 秒）。问题都以 `{severity, code, evidence, fix}` 的形态列出；error 阻断，warning 披露但不阻断。
- **prepare 执行 plan 披露的工作**：导入缓存、地图的构建或增量刷新、warm 池的准备。run 消费 prepare 的产物。
- **dry-run 不要求地图**：缺地图或地图过期时，dry-run 返回只读的计划，不进入 prepare 和 run。它只以 warning 披露续新的成本，不实际续新。
- **会产生内容漂移的步骤排在 prepare 续新之前**，所以次序固定为 import、map、baseline。

## 备选方案与否决理由

- **盲跑，跑到一半才报错**：反面目标。原记录把它列为要避免的形态。
- **dry-run 也要求地图就绪**：取代。预览只为披露成本，不该为它先建图。

## 后果与代价

- **收益**：可以静态发现的问题在 10 秒内全部暴露，并附修复动作。
- **代价与约束**：plan 的硬预算可能让穷查提前结束，此时如实披露 `plan_budget_exhausted`。计划 lint 只供消费方，不作运行门；选面的 fail-loud 不被预览取代。

现行的规则见 [mutation.md](../contracts/mutation.md) 与 [measure-run.md](../contracts/measure-run.md)。
