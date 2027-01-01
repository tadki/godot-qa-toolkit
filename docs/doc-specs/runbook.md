# 操作指南（`docs/runbook/*.md`）——写作契约与格式模板

继承[通用写作契约](_common.md)。本文只写操作指南这一类的专属规则。

## 定位

| 项 | 内容 |
|---|---|
| 读者 | gqt 的使用者：要跑命令、要看懂结果、要排错的人与 agent |
| 回答的问题 | 这个任务怎么跑通、报错了怎么排 |
| 存放路径 | `docs/runbook/*.md`；本仓的运维页在 `.dev/docs/` |
| 语言 | `docs/runbook/` 用英文（与 `--help` 输出一致）；`.dev/docs/` 用中文 |
| 篇幅上限 | 不设单篇上限；位置属现状类，计入文档总量（见[文档维护指引](../doc-maintenance.md)入口） |

## 写作契约

### 写什么

按固定顺序写下面各段，其中专题节按需增减，其余七段每篇都有：

1. When to use：什么情况看本篇，什么情况该看别的篇。
2. Prerequisites：跑之前必须具备什么。
3. Typical examples：典型场景的可复制命令。
4. 专题节（按需）：使用者必须理解的任务或概念。
5. Output & exit codes：使用者视角的输出与退出码。
6. Failure semantics：症状、原因、处置。
7. Boundaries：使用者必须知道的边界。
8. Command reference：与 `--help` 对齐的命令参考。

`docs/runbook/README.md` 是索引页，登记分册并放跨分册的通用约定，不受七段结构约束。

### 不写什么

- 底层原理：归架构现状，给链接。
- 完整字段表：归机器契约，给链接。
- 沿革叙述。
- 只有本仓开发者才需要的实现接口与 lint 规则：归工程指南。

### 怎么写

- 专题节按任务或概念增减，放在 Typical examples 之后、Failure semantics 之前（Output & exit codes 的前后都可以）；其余各段顺序不变。
- 命令可直接复制，并且实跑过；每条示例上方用一行注释说明场景。
- Output & exit codes 只写使用者需要看的键和退出码，字段全表链接到机器契约。
- Failure semantics 用「症状 → 原因 → 处置」表，处置给命令。
- Command reference 与 `gqt <命令> --help` 逐项一致，并写明对齐的版本；`--help` 变了，同一提交更新。
- 需要拆分时按任务或子命令拆，并在 `docs/runbook/README.md` 登记新分册。

## 格式模板

````markdown
# <面名> — <一句话用途>

## When to use

<什么情况看本篇；什么情况该看哪一篇。>

## Prerequisites

- <跑之前必须具备什么；精确规则链接到机器契约。>

## Typical examples

```bash
# <场景>
<可复制命令>
```

<专题节：按任务或概念增减。>

## Output & exit codes

<使用者会看到什么；`0`、`1`、`2` 在本面各意味着什么。字段全表链接到机器契约。>

<专题节：也可以放在这里，Failure semantics 之前。>

## Failure semantics

| Symptom | Cause | What to do |
|---|---|---|
| <原因码或报错文案> | <为什么> | <命令或修法> |

## Boundaries

- <使用者必须知道的边界。>

## Command reference

<旗标表与 `gqt <命令> --help` 逐项一致；写明对齐的 gqt 版本。>
````

## 自检清单

- [ ] 文档总量未超限（检查命令见[文档维护指引](../doc-maintenance.md)第 5 节）。
- [ ] 各段齐全且顺序正确。
- [ ] 每条示例命令实跑通过。
- [ ] Command reference 与 `--help` 逐项一致。
- [ ] 没有原理叙述、字段全表和沿革。
- [ ] 新增分册已在 `docs/runbook/README.md` 与文档索引登记。
