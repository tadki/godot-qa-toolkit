# gqt 文档索引
本页是 gqt 仓库全部文档的入口：哪篇文档讲什么、归哪一类、按什么规范写。写或改文档之前先读[文档维护指引](doc-maintenance.md)；每一类的写作契约与格式模板在 `doc-specs/`。

## 1. 按问题找文档
| 要做什么 | 读 |
|---|---|
| 了解项目是什么、怎么装 | [`README.md`](../README.md) |
| 知道在本仓什么不能做、改之前读什么 | [`CLAUDE.md`](../CLAUDE.md) |
| 跑某个命令，或排查报错 | [`docs/runbook/README.md`](runbook/README.md) 及其分册 |
| 查旗标、JSON 字段、退出码、写入边界的精确定义 | [`docs/contract.md`](contract.md)（入口）与 `docs/contracts/` 分册 |
| 理解模块分层、依赖红线、谁读写缓存 | [`docs/architecture/overview.md`](architecture/overview.md) 与 `docs/architecture/` 各篇 |
| 知道为什么这样设计 | `docs/adr/`，见第 3.4 节 |
| 参与开发：跑测试、加检查器、看 CI 作业与缓存 | [`docs/engineering/README.md`](engineering/README.md)（入口）、[`docs/engineering/add-checker.md`](engineering/add-checker.md) |
| 给项目接入 gqt | [`docs/templates/`](templates/) |
| 查历史设计稿与证据 | [`docs/archive/`](archive/README.md) |
| 写或改任何文档 | [`docs/doc-maintenance.md`](doc-maintenance.md)（维护的单一入口：要写什么，读哪份规范，走哪条路径） |

## 2. 文档类别
每篇文档只归属一类，同一类文档遵守同一份规范。

| 类别 | 职责 | 路径 | 语言 | 篇幅上限 | 规范（写作契约 + 格式模板） |
|---|---|---|---|---|---|
| 门面导航 | 项目是什么、怎么装、从哪继续读 | `README.md` | 英文 | 现状类：只受总量上限约束 | [facade.md](doc-specs/facade.md) |
| Agent 护栏 | 本仓禁令与文档路由 | `CLAUDE.md` | 中文 | 现状类：只受总量上限约束 | [guardrails.md](doc-specs/guardrails.md) |
| 架构现状 | 现在的结构、依赖红线、读写权 | `docs/architecture/*.md` | 中文 | 现状类：只受总量上限约束 | [architecture.md](doc-specs/architecture.md) |
| 机器契约 | 旗标、JSON 字段、退出码、写入边界 | `docs/contracts/*.md`，入口 `docs/contract.md` | 中文 | 现状类：只受总量上限约束 | [machine-contract.md](doc-specs/machine-contract.md) |
| 决策记录 | 为什么这样设计、放弃了什么 | `docs/adr/NNNN-*.md` | 中文 | 增长类：不计数、不限制 | [adr.md](doc-specs/adr.md) |
| 操作指南 | 任务怎么跑通、报错怎么排 | `docs/runbook/*.md`、`.dev/docs/` | 英文（`.dev/docs/` 为中文） | 现状类：只受总量上限约束 | [runbook.md](doc-specs/runbook.md) |
| 工程指南 | 怎么参与开发：测试、扩展、CI | `docs/engineering/*.md` | 中文 | 现状类：只受总量上限约束 | [engineering-guide.md](doc-specs/engineering-guide.md) |
| 接入模板 | 给接入方拷贝的骨架 | `docs/templates/*` | 中文说明 | 现状类：只受总量上限约束 | [adoption-template.md](doc-specs/adoption-template.md) |
| 归档 | 不再演进的原件 | `docs/archive/`、`evidence/`、`.dev/acceptance/` | 不限 | 增长类：不计数、不限制 | [archive.md](doc-specs/archive.md) |
| 文档体系 | 类别、登记、维护方法 | `docs/README.md`、`docs/doc-maintenance.md`、`docs/doc-specs/` | 中文 | 现状类：只受总量上限约束 | [meta.md](doc-specs/meta.md) |

所有类别共同遵守[通用写作契约](doc-specs/_common.md)。文档不设单篇上限，只有总量上限，算法与检查命令见[文档维护指引](doc-maintenance.md)入口。上表的「篇幅上限」按位置分两类：

- **增长类**（不计数、不限制）：`docs/adr/`、`docs/archive/`、`.dev/acceptance/`、`evidence/`、`tests/unit/recordings/`。
- **现状类**（字节数计入总量）：根 `README.md`、`CLAUDE.md`，`.dev/docs/`，以及 `docs/` 下增长类以外的全部文件，含非 `.md` 文件。

其它位置出现 `.md` 文件时检查判红并点名该路径，先登记到其中一类再放文件。为什么这样定见 [ADR-0035](adr/0035-doc-size-cap-scales-with-pure-code.md)。

## 3. 逐篇登记
状态有三种：**就位**（路径、篇幅、语言符合类别契约）、**待迁移**（需要拆分、改写、移动或去重）、**规划中**（位置已定，文件尚未创建）。本页登记的文档当前全部就位，所以表中省略状态列；出现不符合类别契约的文档时，补上状态列并写明下一步。

### 3.1 门面与护栏

| 文档 | 讲什么 |
|---|---|
| [`README.md`](../README.md) | 项目门面：定位、能力、入口树、快速上手、文档导航 |
| [`CLAUDE.md`](../CLAUDE.md) | 主仓保护、测试纪律、文档路由 |

### 3.2 架构现状

| 文档 | 讲什么 |
|---|---|
| [`docs/architecture/overview.md`](architecture/overview.md) | 全局分层、五个一级入口到源码包的映射、主数据流、业务包内按职责拆出的模块、设计原则 |
| [`docs/architecture/module-map.md`](architecture/module-map.md) | 实测依赖矩阵、依赖红线、共享叶模块、延迟导入、未接线模块登记 |
| [`docs/architecture/artifacts-and-cache.md`](architecture/artifacts-and-cache.md) | `.qa-cache/` 与项目外制品的读写矩阵、写入纪律 |
| [`docs/architecture/gutexec.md`](architecture/gutexec.md) | 执行层三个入口、选面投影、通道路由、隔离与槽位闸 |
| [`docs/architecture/mutation-pipeline.md`](architecture/mutation-pipeline.md) | mutation 五阶段流水线当前态、数据流、关键状态 |
| [`docs/architecture/mutation-eta.md`](architecture/mutation-eta.md) | mutation 的耗时估算：静态 ETA、在线 ETA、run 级读侧折叠、校准样本、模块落点 |
| [`docs/architecture/gdself.md`](architecture/gdself.md) | 静态索引 `gdself`：收录范围、索引字段、反查与正查、来源与原因取值、闭包规则、依赖与已知限制 |
| [`docs/architecture/perf.md`](architecture/perf.md) | 性能预算：动态并发上限、机器级账本、接入面、红线与读写矩阵 |
| [`docs/architecture/ledger.md`](architecture/ledger.md)、[`docs/architecture/ledger-consumers.md`](architecture/ledger-consumers.md) | 账本：模块边界与依赖方向、判据单源 `records_state`、三层环境子键、当前测试标记、读写状态与已知限制；原大图消费方盘点（经统一入口、直读文件、只作展示三类）、原字段到账本来源的映射、第 4 块接入映射（建议） |

### 3.3 机器契约

入口是 [`docs/contract.md`](contract.md)：调用形态、分册导航、旧节号对照、deferred 与测试 seam 登记。

| 分册 | 管什么 |
|---|---|
| [`envelope.md`](contracts/envelope.md) | 定位与边界、统一输出 JSON 信封、退出码、`--project-root`、Godot 二进制定位、写入边界、等待上限 |
| [`gherkin.md`](contracts/gherkin.md) | `gherkin` compile / run / mutate：握手与预检、输出与失败语义、变异矩阵、私有目录管线 |
| [`mutation.md`](contracts/mutation.md) | `mutation` 入口、前置、旗标、plan-first、不耐受声明、集成判据 harness |
| [`mutation-selection.md`](contracts/mutation-selection.md) | `mutation` 选面与判定基线：行级真值选面、卡尺寻址、prepare 续新 |
| [`mutation-execution.md`](contracts/mutation-execution.md) | `mutation` 执行机制：W 通道、磁盘影子槽、缓存身份、warm 池、prefilter、差分与续跑 |
| [`mutation-disclosures.md`](contracts/mutation-disclosures.md) | `mutation` 输出与披露：披露治理、测量仪表、进度面、中止契约、validity、耗时估算（ETA） |
| [`mutation-equivalence.md`](contracts/mutation-equivalence.md) | `mutation` 等价账本：系统条目、项目账本 `.gqt-equivalents.json` 的字段与生效规则、守护判定、`site_decisions` 取值、寻址与具名失败 |
| [`measure-static.md`](contracts/measure-static.md) | `measure` complexity / arch / parity / registry-diff |
| [`measure-coverage.md`](contracts/measure-coverage.md) | `measure` coverage：行级映射投影、evidence bundle、遗留 sink 清理 |
| [`measure-run.md`](contracts/measure-run.md) | `measure` suite / run / diagnose：套件定义、双臂编排、union 有效性、性能门、行级归属与增量 |
| [`measure-map.md`](contracts/measure-map.md) | `measure` scope / map-update：测试地图与范围规则 |
| [`ledger-interface.md`](contracts/ledger-interface.md) | 账本统一接口：判据单源 `records_state`、补跑计划、只读入口、`refresh` 账本单轮与 `executor`/`scope_diff`、投影导出、三层环境子键、指针短锁、Gherkin 臂停用与退役开关 |
| [`measure-risk.md`](contracts/measure-risk.md) | `measure` risk：输入校验、资格披露、地图宇宙预检、单次装载 |
| [`gut-and-doctor.md`](contracts/gut-and-doctor.md) | `gut run` 的选面、分片与通道路由、诊断透传；`doctor` 安装自检 |

### 3.4 决策记录

| 编号 | 标题 |
|---|---|
| [ADR-0001](adr/0001-adopt-layered-documentation-system.md) | 采用分层文档体系（十类文档 + 索引 + 维护指引） |
| [ADR-0002](adr/0002-semantic-adoption-of-ub-mutation-system.md) | 变异测试体系的取舍：语义采纳，机制按 gqt 的问题域重造 |
| [ADR-0003](adr/0003-differential-reuse-trusts-proven-kills.md) | 差分复用只信任已证明的杀死 |
| [ADR-0004](adr/0004-stable-id-and-scope-granularity.md) | 稳定 id 与 scope 粒度 |
| [ADR-0005](adr/0005-disk-shadow-slots-replace-memory-injection.md) | 磁盘影子槽取代内存注入 |
| [ADR-0006](adr/0006-resident-worker-channel-with-reset-and-equivalence-gates.md) | 常驻 worker 通道与冷通道并存 |
| [ADR-0007](adr/0007-line-level-runtime-truth-as-primary-selection.md) | 以行级运行时真值作为选面主真值 |
| [ADR-0008](adr/0008-unified-gutexec-execution-layer-and-gut-run.md) | 统一 GUT 执行层 gutexec 与 `gqt gut run` 入口 |
| [ADR-0009](adr/0009-command-surface-converges-to-top-level-entries.md) | 命令面收敛为一级入口加 measure 叶命令，无兼容层 |
| [ADR-0010](adr/0010-attribution-map-unique-per-project.md) | 归属地图项目唯一，位置由代码决定 |
| [ADR-0011](adr/0011-standalone-runner-is-the-official-real-godot-lane.md) | 真机组以运行器为正式跑法 |
| [ADR-0012](adr/0012-ci-godot-binary-verify-before-install.md) | CI 的 Godot 二进制下载先校验再安装 |
| [ADR-0013](adr/0013-prewarm-freshness-proof.md) | prewarm 新鲜度证明 |
| [ADR-0014](adr/0014-real-machine-ci-gate-does-not-block-prs.md) | 真机 CI 门不拦截 PR |
| [ADR-0015](adr/0015-verdict-baseline-from-map-zero-validation-run.md) | mutation 的判定基线取自地图，跑 mutant 之前零验证运行 |
| [ADR-0016](adr/0016-plan-prepare-run-three-stage-flow.md) | mutation 与 measure run 共用 plan → prepare → run 三段式 |
| [ADR-0017](adr/0017-engineering-guides-move-under-docs-engineering.md) | 工程指南收进 `docs/engineering/`，跨库内容退出本仓文档 |
| [ADR-0018](adr/0018-ci-godot-cache-stores-the-unpacked-executable.md) | CI 缓存的 Godot 是解压后的单个可执行文件 |
| [ADR-0019](adr/0019-hangs-count-as-kills.md) | 卡住两次即击杀，卡住登记冷热共用（取代 ADR-0003 的 D5 口径） |
| [ADR-0020](adr/0020-errors-are-not-kills.md) | 报错不算击杀，划清 gqt 与测试的边界 |
| [ADR-0021](adr/0021-differential-reuse-convergence-and-equivalence-ledger.md) | 差分复用收敛与等价账本：跳过判断单源化，身份只放影响杀活可信度的因素（收紧 ADR-0003 的 D4 并退役其 D5，修订 ADR-0019 的沿用条件） |
| [ADR-0022](adr/0022-site-identity-content-signature-and-scope-hash.md) | 位点身份只用内容签名与 scope 哈希，不用绝对行号（修订 ADR-0004 的 D3） |
| [ADR-0023](adr/0023-mutation-eta-online-and-read-side-fold.md) | mutation 的耗时估算：dry-run 给静态先验，正式 run 用在线动态 ETA，run 级值由读侧折叠得出 |
| [ADR-0024](adr/0024-load-time-site-class.md) | 不可插桩且没有映射测试的位点归 `load_time`，不判 `uncovered` |
| [ADR-0025](adr/0025-enumerable-tests-directory.md) | 普通目录 `--tests` 的选面可枚举，与显式脚本清单同摘要，击杀可沿用（补充 ADR-0021 的 D3） |
| [ADR-0026](adr/0026-d003-runtime-grammar-override.md) | D-003 运行时语法覆盖层：让 gdtoolkit 接受字符串键的 Lua 风格字典，消毒器按位置判定放宽 |
| [ADR-0027](adr/0027-reset-gates-removal-and-g3-deferred.md) | 删除 reset_gates.py 模型模块，G3 静态重放门登记为 deferred 设计稿 |
| [ADR-0028](adr/0028-gdself-full-path-sources-unindexed-targets-query-targets.md) | gdself 按完整路径字面量建边，未索引目标按路径可查，并提供正向查询 |
| [ADR-0029](adr/0029-ledger-key-immutable-objects-and-transition-gates.md) | 账本 key 内容寻址不可变对象与过渡期组合读门、一次全量回退及导出边界 |
| [ADR-0030](adr/0030-dynamic-concurrency-cap-via-perf-and-machine-ledger.md) | 并发与资源决策统一交给性能模块 perf，按可用内存与 CPU 负载动态裁定并以机器级账本协调多进程 |
| [ADR-0031](adr/0031-ledger-single-source-read-gate-and-no-full-fallback.md) | 账本路径以逐记录判据为单源、环境子键分三层并取消全量回退（修订 ADR-0029 第 3、4 点） |
| [ADR-0032](adr/0032-bazel-ledger-selection-and-two-tier-ci.md) | 账本选测与两层 CI（取代 ADR-0014，关闭 Nx / Turborepo 旧提议） |
| [ADR-0033](adr/0033-python-baseline-312.md) | Python 基线收敛为 3.12 |
| [ADR-0035](adr/0035-doc-size-cap-scales-with-pure-code.md) | 文档大小上限按纯代码大小的比例定，只限总量、不限单篇（取代 ADR-0001 的篇幅上限表；篇幅改由 lint 把关） |
| [ADR-0036](adr/0036-env-readonly-and-godot-bin-override-via-session-slot.md) | `src/` 内环境变量只读不写，Godot 二进制覆盖值改走会话槽 |
| [ADR-0037](adr/0037-mutable-state-registry-only-shrinks-frozen-at-69.md) | 模块级可变状态登记表只减不增，冻结在 69 条 |
| [ADR-0038](adr/0038-file-length-gate-drops-baseline-whitelist.md) | 行数门取消基线白名单 |

### 3.5 操作指南

`docs/runbook/` 每册七段固定，Command reference 与 `--help` 逐项一致；按面进入见 [`docs/runbook/README.md`](runbook/README.md)。

| 分册 | 讲什么 |
|---|---|
| [`runbook/README.md`](runbook/README.md) | runbook 索引、命令树、通用调用约定、手工起引擎的隔离写法、等待上限 |
| [`runbook/gherkin.md`](runbook/gherkin.md)、[`runbook/gherkin-failures.md`](runbook/gherkin-failures.md) | `gherkin` compile / run / mutate 的用法、命令参考与失败语义、写入清理边界 |
| [`runbook/mutation.md`](runbook/mutation.md) | mutation 的 plan-first 流程、示例、命令参考 |
| [`runbook/mutation-selection.md`](runbook/mutation-selection.md) | 选面语义、卡尺、续行折叠 |
| [`runbook/mutation-verdicts.md`](runbook/mutation-verdicts.md) | 判定基线与差分复用 |
| [`runbook/mutation-parallelism.md`](runbook/mutation-parallelism.md) | 分片矩阵、生效并发、opt-in 加速开关 |
| [`runbook/mutation-output.md`](runbook/mutation-output.md) | `summary` 与条件披露键 |
| [`runbook/mutation-failures.md`](runbook/mutation-failures.md) | 中止形态、具名失败、写入边界 |
| [`runbook/mutation-equivalence.md`](runbook/mutation-equivalence.md) | 等价账本：系统条目、项目条目的登记与失效、总开关、相关输出键 |
| [`runbook/measure.md`](runbook/measure.md) | measure 总览、`suite`、`scope` |
| [`runbook/measure-run.md`](runbook/measure-run.md) | `measure run` 的流程与输出 |
| [`runbook/measure-run-failures.md`](runbook/measure-run-failures.md) | 测量链的失败语义、边界、进度行 |
| [`runbook/measure-map.md`](runbook/measure-map.md)、[`runbook/measure-map-failures.md`](runbook/measure-map-failures.md)、[`runbook/measure-map-increment.md`](runbook/measure-map-increment.md) | `map-update` 的输出与增量台账、失败语义与插桩中断恢复、增量腿与重跑面上限 |
| [`runbook/measure-diagnose.md`](runbook/measure-diagnose.md) | `diagnose` 与验收性能 harness |
| [`runbook/crap.md`](runbook/crap.md)、[`runbook/crap-failures.md`](runbook/crap-failures.md) | CRAP 公式、阈值、输出与输入面；不得分情形与 `--performance-file` 规则 |
| [`runbook/guards.md`](runbook/guards.md) | `measure` arch / parity / registry-diff |
| [`runbook/doctor.md`](runbook/doctor.md) | 安装一致性自检 |
| [`runbook/gut.md`](runbook/gut.md) | `gut run` 用法、信封、诊断透传、已知边界 |
| [`runbook/perf-budget.md`](runbook/perf-budget.md) | 性能预算：动态并发上限、`summary.perf`、预算失败排错、宿主兜底建议 |
| [`.dev/docs/repo-sync.md`](../.dev/docs/repo-sync.md) | repo-sync 守护的运行、配置与告警 |

### 3.6 工程指南

| 文档 | 讲什么 |
|---|---|
| [`docs/engineering/README.md`](engineering/README.md) | 入口：两条车道、本库的测试放哪、CI 触发与必需检查、常用命令、分册导航 |
| [`docs/engineering/testing-lint.md`](engineering/testing-lint.md) | 静态 lint 门 S1–S8、L1–L10、E1–E4 与 D1–D5、18 条用例上限与基线、未定义名门 F821、Bazel 门目标与新增真机用例写法 |
| [`docs/engineering/testing-replay.md`](engineering/testing-replay.md) | 录制回放、重录比对、录制件的冻结约束 |
| [`docs/engineering/testing-gate.md`](engineering/testing-gate.md) | 运行态门 standalone：判据、分片、聚合、清理；Bazel 真机车道与「真机影响因素盘点表」 |
| [`docs/engineering/testing-ci-gate.md`](engineering/testing-ci-gate.md) | 真机 CI 巡检 `ci-realmachine`（作业、触发、装 Godot 与升版、红源通知）与 Bazel 门禁 CI（缓存模板、预热、git 鉴权、ruleset 切换与回滚） |
| [`docs/engineering/testing-eta-acceptance.md`](engineering/testing-eta-acceptance.md) | ETA 准确率验收：冻结 calibration 快照、全新 hold-out、`score` 判据 |
| [`docs/engineering/testing-bazel.md`](engineering/testing-bazel.md) | Bazel 快车道与真机车道：账本与新鲜度、依赖锁、KOL 输入、标签语义与选测闭包、CI 门禁与缓存、常用命令 |
| [`docs/engineering/add-checker.md`](engineering/add-checker.md) | 新增检查器的三层结构、步骤与通过判据 |

### 3.7 接入模板

| 文档 | 讲什么 |
|---|---|
| [`docs/templates/testing_api.gd.md`](templates/testing_api.gd.md) | 适配层接口模板 |
| [`docs/templates/probe_library.gd.md`](templates/probe_library.gd.md) | 探针库参考模板 |
| [`docs/templates/pure_core_skeleton.md`](templates/pure_core_skeleton.md) | Pure Core 目录骨架 |
| [`docs/templates/adoption_spec.md`](templates/adoption_spec.md) | 接入规范与验收清单 |
| [`docs/templates/gherkin_gauntlet.sh`](templates/gherkin_gauntlet.sh) | gauntlet 脚本 |

### 3.8 归档

| 位置 | 讲什么 |
|---|---|
| [`docs/archive/`](archive/README.md) | 登记表加原件：两库拆分设计稿、三份硬化证据数据 |
| `evidence/` | SEE-1594 各步的证据数据 |
| `.dev/acceptance/` | SEE-1394 各步的验收裁决 |

### 3.9 文档体系

| 文档 | 讲什么 |
|---|---|
| [`docs/README.md`](README.md) | 本索引 |
| [`docs/doc-maintenance.md`](doc-maintenance.md) | 文档维护指引：维护者入口表、小改动的短路径、全流程六步、同步文档模块、例行维护 |
| `docs/doc-specs/*.md` | 通用写作契约一份，类别规范十份；入口 [\_common.md](doc-specs/_common.md) |

## 4. 不属于本文档体系的文本资产
| 资产 | 性质 | 归谁管 |
|---|---|---|
| `features/*.feature` | pytest-bdd 规格，由 `tests/bdd/` 的用例消费 | 测试体系，见 [`docs/engineering/README.md`](engineering/README.md) |
| `benchmarks/*.py` | 基准脚本，说明写在文件头注释 | 随代码走 |
| `tests/unit/recordings/c3r6/PROVENANCE.md` | 随录制件的来源与许可声明 | 随资产走 |
| 源码 docstring 与 `gqt --help` | 行为的事实源 | 机器契约与操作指南与它们对齐；源码里按旧节号引用契约的写法，从入口的旧节号对照找 |
| 平台技能 `gqt-cli`、`gqt-mutation-guide` | 仓外的 gqt 用法文档 | 与本仓契约和 runbook 对应；修改须经 Owner 批准 |

## 5. 登记规则
- 新增、移动、改名文档，或改变文档的类别，同一提交更新第 3 节。
- `docs/` 下每篇文档都必须在登记表里。没登记的就是孤儿文档，发现即补登或归位。
- 状态只取三种值之一；状态变化时写明下一步。
- 登记表只写位置、类别、状态与一句话内容，不写正文。
