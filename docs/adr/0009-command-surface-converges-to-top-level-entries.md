# ADR-0009：命令面收敛为一级入口加 measure 叶命令，无兼容层

- **状态**：Accepted
- **日期**：2026-11-15（提交 `c575417`）；第五个一级入口 `gut` 为 Owner 2026-11-30 裁决，2026-12-06 落地；2026-12-11 补录
- **关联**：SEE-1583、SEE-1706（M8）；入口的抽取见 ADR-0008

## 背景

v0.2.x 的 CLI 是十几个并列的一级命令：accept、arch、attr-update、canonical、canonical-diagnose、complexity、coverage、parity、recipe、registry、risk、mutation、doctor。测量、评分和诊断类命令与验收、变异并列铺开，调用方要在平铺的一长串里找命令；`registry diff` 还带一层子命令组。

## 决策

- **一级入口按能力域收敛**：`gherkin`（验收管线，含 compile、run、mutate）、`mutation`、`measure`（测量、评分与诊断全部收编为叶命令）、`doctor`。
- **measure 的叶命令**：suite、scope、run、diagnose、map-update、coverage、complexity、arch、parity、registry-diff、risk，其中 `scope` 是后来新增的。`registry diff` 扁平化为 `registry-diff`。除 gherkin 的三个子命令外没有三级命令。
- **`accept` 更名为 `gherkin`**：acceptance 只用来指被测项目的验收面，不再是命令名。
- **无兼容层**：旧的一级入口全部删除，调用即 argparse 报错、exit `2`。不保留别名，不做 argv 重写，没有隐藏的 parser，也不给弃用警告。
- **输出与版本化标识同步**：stdout 的 `tool` 值改为新的命令路径；版本化标识随之下一版，旧 schema 不双读。内部命名跟随新语义。
- **第五个一级入口 `gut`**（Owner 2026-11-30 裁决）：只有 `run`，`tool` 值恒为 `gut.run`。

## 备选方案与否决理由

- **保留旧名的别名、argv 重写、隐藏 parser 或弃用警告**：全部不保留。原记录未载明理由，只留下了「无兼容迁移」这个定案。
- **维持平铺的一级命令**：取代。原记录未载明理由。

## 后果与代价

- **收益**：整个命令面一屏看得完，每类读者只进自己那个入口。
- **代价与约束**：升级是破坏性的。调用方必须改命令名，没有过渡期；消费旧 schema 产物的下游要跟着升。v0.3.0 的次版本号因此携带了破坏性的 CLI 与契约变更。
- **守卫**：有测试守住旧的调用形态，旧名字不得回流。

现行的命令面见 [envelope.md](../contracts/envelope.md)。
