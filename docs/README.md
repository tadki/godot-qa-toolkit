# gqt 文档索引

本页是 gqt 仓库全部文档的入口：哪篇文档讲什么、归哪一类、按什么规范写、现在是什么状态。写或改文档之前先读[文档维护指引](doc-maintenance.md)；每一类的写作契约与格式模板在 `doc-specs/`。

## 1. 按问题找文档

| 要做什么 | 读 |
|---|---|
| 了解项目是什么、怎么装 | [`README.md`](../README.md) |
| 知道在本仓什么不能做、改之前读什么 | [`CLAUDE.md`](../CLAUDE.md) |
| 跑某个命令，或排查报错 | [`docs/runbook/README.md`](runbook/README.md) 及其分册 |
| 查旗标、JSON 字段、退出码、写入边界的精确定义 | [`docs/contract.md`](contract.md)（迁移目标 `docs/contracts/`） |
| 理解模块分层、依赖红线、谁读写缓存 | `docs/architecture/`（规划中）；现有材料在 [`docs/mutation-architecture.md`](mutation-architecture.md) 与契约的边界章节 |
| 知道为什么这样设计 | `docs/adr/`，从 [ADR-0001](adr/0001-adopt-layered-documentation-system.md) 开始 |
| 参与开发：跑测试、加检查器、看 CI 归属 | [`docs/testing.md`](testing.md)、[`docs/new-checker.md`](new-checker.md)、[`docs/ci-cache-matrix.md`](ci-cache-matrix.md) |
| 给项目接入 gqt | [`docs/templates/`](templates/) |
| 查历史设计稿与证据 | 归档类，见第 3.6 节 |
| 写或改任何文档 | [`docs/doc-maintenance.md`](doc-maintenance.md) |

## 2. 文档类别

每篇文档只归属一类，同一类文档遵守同一份规范。

| 类别 | 职责 | 路径 | 语言 | 篇幅上限 | 规范（写作契约 + 格式模板） |
|---|---|---|---|---|---|
| 门面导航 | 项目是什么、怎么装、从哪继续读 | `README.md` | 英文 | ≤150 行且 ≤12KB | [facade.md](doc-specs/facade.md) |
| Agent 护栏 | 本仓禁令与文档路由 | `CLAUDE.md` | 中文 | ≤100 行且 ≤8KB | [guardrails.md](doc-specs/guardrails.md) |
| 架构现状 | 现在的结构、依赖红线、读写权 | `docs/architecture/*.md` | 中文 | 单篇 ≤250 行且 ≤30KB | [architecture.md](doc-specs/architecture.md) |
| 机器契约 | 旗标、JSON 字段、退出码、写入边界 | `docs/contracts/*.md` | 中文 | 单篇 ≤300 行且 ≤40KB | [machine-contract.md](doc-specs/machine-contract.md) |
| 决策记录 | 为什么这样设计、放弃了什么 | `docs/adr/NNNN-*.md` | 中文 | 单篇 ≤120 行且 ≤12KB | [adr.md](doc-specs/adr.md) |
| 操作指南 | 任务怎么跑通、报错怎么排 | `docs/runbook/*.md`、`.dev/docs/` | 英文（`.dev/docs/` 为中文） | 单篇 ≤200 行且 ≤20KB | [runbook.md](doc-specs/runbook.md) |
| 工程指南 | 怎么参与开发：测试、扩展、CI | `docs/*.md` | 中文 | 单篇 ≤300 行且 ≤30KB | [engineering-guide.md](doc-specs/engineering-guide.md) |
| 接入模板 | 给接入方拷贝的骨架 | `docs/templates/*` | 中文说明 | 不设 | [adoption-template.md](doc-specs/adoption-template.md) |
| 归档 | 不再演进的原件 | `docs/archive/`、`evidence/`、`.dev/acceptance/` | 不限 | 不设 | [archive.md](doc-specs/archive.md) |
| 文档体系 | 类别、登记、维护方法 | `docs/README.md`、`docs/doc-maintenance.md`、`docs/doc-specs/` | 中文 | 索引 ≤200 行；指引 ≤450 行且 ≤40KB；规范单份 ≤150 行 | [meta.md](doc-specs/meta.md) |

所有类别共同遵守[通用写作契约](doc-specs/_common.md)。KB 按 1000 字节计，用 `wc -c` 量。

## 3. 逐篇登记

状态有三种：**就位**（路径、篇幅、语言符合类别契约）；**待迁移**（需要拆分、改写、移动或去重，下一步见[指引第 8 节](doc-maintenance.md#8-现行迁移把现有文档搬到目标布局)）；**规划中**（位置已定，文件尚未创建）。

### 3.1 门面与护栏

| 文档 | 讲什么 | 状态 | 备注 |
|---|---|---|---|
| `README.md` | 项目门面：定位、能力、入口树、快速上手、文档导航 | 待迁移 | 超限，第 3 步 |
| `CLAUDE.md` | 主仓保护、测试纪律、文档路由 | 就位 | |

### 3.2 架构现状、机器契约、决策记录

| 文档 | 讲什么 | 状态 | 备注 |
|---|---|---|---|
| `docs/architecture/` | 模块依赖图、制品读写矩阵、执行层、各流水线 | 规划中 | 第 1 步 |
| `docs/mutation-architecture.md` | mutation 五阶段流水线与设计思想，含 GUT 执行层说明 | 待迁移 | 混有决策记录与沿革，第 1 步 |
| `docs/contracts/` | 按域拆分的契约分册 | 规划中 | 第 2 步 |
| `docs/contract.md` | 对外行为的权威定义 | 待迁移 | 超限，第 2 步拆分后留作入口 |
| `docs/adr/` | 决策记录 | 就位 | 现有 ADR-0001（Accepted）；历史决策补录见第 1 步 |

### 3.3 操作指南

| 文档 | 讲什么 | 状态 | 备注 |
|---|---|---|---|
| `docs/runbook/README.md` | runbook 索引、命令树、通用调用约定 | 待迁移 | 与契约重复的通用约定待去重，第 3 步 |
| `docs/runbook/gherkin.md` | `gherkin` compile、run、mutate | 待迁移 | 超限，第 3 步 |
| `docs/runbook/mutation.md` | mutation 流程、选面、判定、输出 | 待迁移 | 超限，第 3 步 |
| `docs/runbook/measure.md` | measure 链各子命令与命令参考 | 待迁移 | 超限，第 3 步 |
| `docs/runbook/crap.md` | CRAP 公式、阈值与 `measure risk` | 待迁移 | 超限，第 3 步 |
| `docs/runbook/guards.md` | arch、parity、registry-diff、doctor | 待迁移 | 超限，第 3 步 |
| `docs/runbook/gut.md` | `gut run` 用法、信封、诊断透传 | 待迁移 | 语言与越界内容待归位，第 3 步 |
| `.dev/docs/repo-sync.md` | repo-sync 守护的运行、配置与告警 | 就位 | |

### 3.4 工程指南

| 文档 | 讲什么 | 状态 | 备注 |
|---|---|---|---|
| `docs/testing.md` | 本仓自测体系：车道、lint 门、录制回放、运行态门、CI 门 | 待迁移 | 超限，第 3 步 |
| `docs/new-checker.md` | 新增检查器的三层结构与步骤 | 就位 | |
| `docs/ci-cache-matrix.md` | 三个仓库的 CI 缓存矩阵、测试归属判据 | 待迁移 | 对账流水待剥离，第 3 步 |
| `docs/godot-binary-cache-design.md` | CI 缓存 Godot 二进制的方案 | 待迁移 | 日期补记待剥离，第 3 步 |

### 3.5 接入模板

| 文档 | 讲什么 | 状态 |
|---|---|---|
| `docs/templates/testing_api.gd.md` | 适配层接口模板 | 就位 |
| `docs/templates/probe_library.gd.md` | 探针库参考模板 | 就位 |
| `docs/templates/pure_core_skeleton.md` | Pure Core 目录骨架 | 就位 |
| `docs/templates/adoption_spec.md` | 接入规范与验收清单 | 就位 |
| `docs/templates/gherkin_gauntlet.sh` | gauntlet 脚本 | 就位 |

### 3.6 归档

| 文档 | 讲什么 | 状态 | 备注 |
|---|---|---|---|
| `docs/archive/` | 历史设计稿与证据数据的归档目录 | 规划中 | 第 3 步 |
| `docs/see1268-qa-toolkit-design.md` | 两库拆分与同步的设计稿 | 待迁移 | 移入归档，第 3 步 |
| `docs/see1405-hardener-evidence.json`、`docs/see1416-hardener-evidence.json`、`docs/see1463-hardener-evidence.json` | 硬化步骤的证据数据 | 待迁移 | 移入归档，第 3 步 |
| `evidence/` | SEE-1594 各步的证据数据 | 就位 | 原位保留 |
| `.dev/acceptance/` | SEE-1394 各步的验收裁决 | 就位 | 原位保留 |

### 3.7 文档体系

| 文档 | 讲什么 | 状态 | 备注 |
|---|---|---|---|
| `docs/README.md` | 本索引 | 就位 | |
| `docs/doc-maintenance.md` | 文档维护指引 | 就位 | |
| `docs/doc-specs/*.md` | 各类文档的写作契约与格式模板 | 就位 | 通用契约一份，类别规范十份 |

## 4. 不属于本文档体系的文本资产

| 资产 | 性质 | 归谁管 |
|---|---|---|
| `features/*.feature` | pytest-bdd 规格，由 `tests/bdd/` 的用例消费 | 测试体系，见 [`docs/testing.md`](testing.md) |
| `benchmarks/*.py` | 基准脚本，说明写在文件头注释 | 随代码走 |
| `tests/unit/recordings/c3r6/PROVENANCE.md` | 随录制件的来源与许可声明 | 随资产走 |
| 源码 docstring 与 `gqt --help` | 行为的事实源 | 机器契约与操作指南与它们对齐 |
| 平台技能 `gqt-cli`、`gqt-mutation-guide` | 仓外的 gqt 用法文档 | 与本仓契约和 runbook 对应；修改须经 Owner 批准 |

## 5. 登记规则

- 新增、移动、改名文档，或改变文档的类别，同一提交更新第 3 节。
- `docs/` 下每篇文档都必须在登记表里。没登记的就是孤儿文档，发现即补登或归位。
- 状态只取三种值之一；状态变化时在「备注」写明下一步。
- 登记表只写位置、类别、状态与一句话内容，不写正文。
