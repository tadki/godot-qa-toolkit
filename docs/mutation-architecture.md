# gqt Mutation 架构与设计思想（SEE-1417/1420 体系提炼）

> 权威来源：`src/godot_qa_toolkit/mutation/`（实现；GUT 执行层在叶包 `src/godot_qa_toolkit/gutexec/`，见 §13）与定案《SEE-1417-mutation-upgrade-plan.md》（SEE-1420 issue 附件）。本文管**设计思想与体系谱系**；接口契约见 [contract.md](contract.md) §4.3/§4.4，操作指引见 Multica 技能 `gqt-cli` / `gqt-mutation-guide`。实现与本文冲突时以代码为准并回改本文档。
>
> 体系源流：Uncle Bob（Robert C. Martin）在 clean-code 生态公开的变异测试性能优化实践（Clojure/SPEC 变异工作流）。SEE-1417 以 plan-debate（三草案 + 两轮对抗讨论）完成差距对照与取舍定案，SEE-1420 落地。本文明确定位为**语义采纳、机制按问题域重造**——不逐件照搬。

## 1. Uncle Bob 体系对照（7 层，语义 vs 机制）

取舍原则：**每一层先拆出"它解决什么问题"（语义），再检查 gqt 的问题域是否相同**；语义相同则采纳，机制不同则按 gqt 域重造或拒绝。

| 层 | UB 机制 | 语义（问题） | gqt 定案 | 理由 |
|---|---|---|---|---|
| L1 | 单文件靶向 + `--scan` + 大文件警告熔断 | 先算清要跑多少，别盲跑 | **部分采纳**：拒绝单文件靶向（多文件 + worker 池是 gqt 既有优势）；`--dry-run` 升级为差分计数预估；新增 `--mutation-warning`（默认 50，截断前全量计数）+ 截断 N/M 强制披露 | 警告熔断的语义保留；靶向的机制与 gqt 域优势冲突 |
| L2 | 函数级 SHA-256 差分 + 快照持久化 | 没变的东西不重跑 | **采纳（核心）**：scope 级哈希差分 + per-file manifest + 差分跳过规则 + survived 永不缓存信任 | 语义完全同构；哈希粒度按 GDScript 结构重定义（见 §2） |
| L3 | 覆盖率前置过滤（历史形态挂 `--reuse-coverage` 旗标——该旗标已随 SEE-1594 A13 退役） | 没被测试覆盖的 mutant 不用跑 | **采纳并升级为同源投影**：`/2` 派生缓存（绑定映射内容与执行证据）→ 新鲜 `/7` map 现场投影；手动 `/1` store 已退役；provenance/绑定校验 + 可插桩锚语义（不可插桩行 ≠ uncovered） | 同一轮插桩的行事实服务选面与过滤；无需为默认 mutation 再跑一次 coverage |
| L4 | 沙盒目录克隆 + 多进程 worker 池 | 隔离变异副作用 + 并行执行 | **SEE-1420 拒绝沙盒（内存注入）；SEE-1550 反转为 per-worker 隔离磁盘影子槽**（hardlink COW，无硬链接 FS 退真拷贝；`.godot` 整树实拷贝） | take_over_path 内存注入存在可达性缺口：启动前完成的 autoload / preload / 组合根装配继续持有旧 Script（KOL 23 autoload 实证，假 survived）；hardlink COW 把拷贝税压到被改写文件本身，槽归还断言保留「中断无残骸」性质 |
| L5 | baseline 动态超时熔断 | 超时判定要随基线耗时自适应 | **采纳（小改）**：自适应上限 = `max(timeout, baseline×F+1)`，`--timeout-factor` 默认 2.0 只放大不收紧；**拒绝 UB 默认 10**（JVM 抖动所迫，gqt 域无此噪声） | 倍数是环境参数不是语义 |
| L6 | Babashka 快启动 / no-mutate / 常驻热 worker | 削启动税 + 跳过不可变区域 | **no-mutate 采纳**（`# gqt: no-mutate` 函数级 + 行级）；**Babashka 不适用**（gqt 是 Python 常驻 CLI，无冷启动问题）；**常驻热 worker 拒绝本轮降 backlog**（Godot 引擎级状态泄漏风险，重启条件量化见定案 §五） | 快启动语义在 gqt 域不存在；热 worker 的假 verdict 代价不对称 |
| L7 | `--mutation` / `--lines` 单点重跑 | 秒级复核单个位点 | **采纳并扩展**：稳定 id 或行号规格（单行/区间/多段）选中位点，使用选中行的测试集合并集；1 baseline + N selected，绕过 coverage 前置过滤。与差分复用的关系分两种（SEE-1691，§14）：`--mutation` 单 id 强制新执行，是防假阴性的公平抽查通道；`--lines` / `file#lines` 行寻址在无失效因素时复用 v2 条目 | 卡尺只收窄位点与测试面，不改变 kill 判定 |

## 2. gqt Mutation 架构：五阶段流水线

```
源文件 ─▶ ① scope manifest 提取 ─▶ ② 差分引擎 ─▶ ③ 预算规划 ─▶ ④ worker 池执行 ─▶ ⑤ resume v2 持久化
              │                      │               │               │                  │
        scopemanifest.py        diffengine.py    planner.py     executor.py          resume2.py
        （ops.py 产 mutant）   （resume2 读盘）  （timing 协商）  （+gutexec/shadow·shadowpool/beacon） （coverlink 供锚）
```

### ① scope manifest 提取 — `scopemanifest.py`（+ `ops.py` 变异点收集）

- scope 集 = 顶层 func + 内部 class 整体黑盒 + module（非 func 顶层声明：class_name/@export/const/signal）；lambda 归外层 func；无变异位点的 scope 不进 manifest（省 hash 与存储）。
- 位点 id = `<file>#<scope_id>#<n>`：scope_id 带 `func:`/`class:` kind 前缀（跨 kind 同名不碰撞），同 kind 同名消歧 `func:foo#2`，n 为 scope 内 1-based 扫描序。
- header hash（module scope）只收非 func 顶层声明——func 变更绝不触发全文件重跑（单向保守，见 D2）。
- `ops.py` 承担 AST 级变异点收集与语法预检（invalid_mutant 提前剔除，不跑 GUT）。

### ② 差分引擎 — `diffengine.py`（读 `resume2.py` 落盘）

- manifest 在场即差分（默认开启），跳过规则：未改 scope 且上次 killed/suspect/invalid_mutant → 复用；survived / timeout / timeout_pinned / run_error → **永远重跑**；scope hash 变更 → 该 scope 全跑；header hash 变更 → 全文件全跑；hash 全同 → 零执行速断。
- `--mutate-all` 是唯一显式退路；被跳过位点逐条 id 披露 `diff_skipped`。寻址面与差分的关系分两种（SEE-1691，§14）：`--mutation` 单 id 强制新执行；`--lines` / `file#lines` 行寻址与串行路径共用同一判定面与 killer 证书校验，无失效因素即复用。

### ③ 预算规划与行级选面 — `planner.py` / `truth_select.py`（+ timing store 协商）

- 默认 `--select line`：从 `/7` map 的 `line_to_tests` 与 `script_to_lines` 取得每个位点所在行的测试脚本集（续行位点先折叠到其语句起始行，见 §14），按 `frozenset(line→tests)` 签名分组；同签名位点共享一个内容寻址选择目录与 baseline。冷通道的同签名组内再按 mutant 分片，`worker-reset/1` 目标不拆分（§14）。`fn` / `file` 只作显式校准和回退视图，`full` 只作显式全脸审计。
- 显式 `--lines` 支持单行、连续区间与多段，先与实际位点求交并披露 `requested / hit / skipped_no_site`；`--mutation` 与 `--lines` 都使用选中行的测试并集，无映射位点在卡尺通道披露后公平执行。
- budget 按**差分后 retry 数**计（截断保序，拒轮转）；位点数 > budget 强制披露 `total_sites`。
- 自适应 timeout：baseline 永远实测（判定语义），timing store 历史 p90 只喂预算锚（缓存锚只抬下限）；`--timeout-factor` 可覆盖放大系数。
- resume key 负面清单：`--mutation-warning`、`--timeout-factor`、`timeout_streak` 绝不进任何 key——调配置不引发重跑。行级选择目录 glob 仍在 key 内，组面改变会自然失效旧条目，避免跨测试集假复用。

### ④ worker 池执行 — `executor.py`（+ GUT 执行层叶包 `gutexec/`，见 §13；`gutrun.py` / `inject.py` / `godot_gate.py` 等纯转发模块已随 SEE-1706 M8 删除）

- 默认并行（jobs = `max(2, cpu//2)`），单文件同样 per-mutant 分片；变异点 ≤ jobs 自动退串行；共享 baseline 快照（worker 自跑 baseline 会 N 倍放大启动税且污染 timeout 锚）。
- 磁盘影子注入（SEE-1550 M0，反转 SEE-1420 内存注入）：每 worker 隔离 hardlink COW 影子槽（`.godot` 整树实拷贝），mutant 经「临时文件 + `os.replace`」于引擎启动前写入影子内目标 `.gd`，真实仓零写入；四级 beacon（磁盘读回哈希 → load 编译 → autoload 同源 → GUT 运行证据）钉住全加载形态可达性；Linux/win64 统一持久 warm 池（池锁不可用时才回退 fresh ext4 农场），分层新鲜度权威 + 每轮具名 reason（`shadow.py` / `shadowpool.py` / `beacon.py`；建槽克隆原语在叶包 `gutexec.workspace`，`shadow.py` 按名转发，见 §13）。
- kill 判定 = 失败测试名集合相对 baseline 的差集（不看 exit code）；`GlobalGodotGate`（定义在 `gutexec.engine`；旧名 `mutation/godot_gate.py` 已随 SEE-1706 M8 删除）跨进程 flock 槽位闸统一 mutation/coverage 的 Godot 并发上限。
- GUT 子进程调用与 launch-failure 甄别由叶包承担（`gutexec.cold` / `gutexec.parse`；旧名 `mutation/gutrun.py` 已随 SEE-1706 M8 删除；毒条目防护：启动失败类 run_error 不落盘，后续差分/续跑不得误复用）。

### ⑤ resume v2 持久化 — `resume2.py`（+ `coverlink.py` 覆盖事实）

- 落盘 `<root>/.qa-cache/gqt-mutation-resume-v2/<file-key>/`：manifest.json（per-file 索引层：schema/header hash/含位点 scope hash 表，收尾方单点写）+ `<stable-id>.json`（per-mutant 条目：verdict + 全签名五元组 + scope_hash + timeout_streak）。
- tmp + `os.replace` 原子写；各 worker 各写各 id，无跨 worker 竞态；损坏/身份不符条目 = 拒收重跑，绝不脏合并。
- timeout_streak：复用位点重判仍 timeout → +1；streak ≥ 2 → 独立 verdict `timeout_pinned`（永不并入 killed、不计 ok 门禁、持续可见）；任一后续 run 非超时 → 解除清零。毒 run 守卫：单 run timeout ≥50% 且 ≥5 条 → 本窗口 streak 挂起并披露。
- `coverlink.py` 统一 prefilter 数据源：手动 `/1` store 已物理退役；默认行级选面把同一轮 `/7` 行事实按实际 `tests_glob` 投影成 `/2` 派生缓存，或在新鲜 map 上现场投影。`/2` 绑定映射内容与执行证据；源码、recipe、测试面或身份绑定漂移即失效，全部层不可用时回退不过滤，宁多跑不假阴性。

## 3. 优化思想提炼（抽象层）

1. **哈希换算力**：用 SHA（scope 级 + header 级）把"要不要跑"变成 O(1) 判定——算力买断执行力。差分的正确性不在哈希本身而在**跳过规则的白名单**：只有"可证明不受影响"的位点才允许跳过。
2. **差分保真（宁重跑不假绿）**：加速必须以不产生假绿为前提。survived / timeout / timeout_pinned / run_error 永不缓存信任——缓存只加速"已证明的杀死"，从不加速"未证明的存活"。红线优先于任何性能收益。
3. **卡尺闭环**：稳定 id 与行规格是差分体系的"卡尺"——补测迭代里 survivor → 补断言 → `--mutation <id>` 复核，或用 `--lines 10-20,30` 一次覆盖多个改动段；选中位点使用对应行的测试并集，把验证成本收敛到实际改动面。两种卡尺都是覆盖率过滤的防假阴性抽查通道（无映射位点也可公平执行）；对差分复用只有 `--mutation <id>` 仍是抽查通道——它恒强制新执行，而 `--lines` 行寻址在无失效因素时复用已判定的 v2 条目（§14）。
4. **质量不降的显式化**：每一次跳过都必须留下机器可查的痕迹——`diff_skipped` 逐条 id、`untouched_ranges` 行号区间、`uncovered` 独立 verdict、verdict 全签名五元组防 id 漂移、timeout_pinned 永不洗白进 killed。**信息不披露 = 优化不合法**。
5. **机制适配性（语义 vs 机制分离）**：UB 的沙盒克隆、Babashka 启动器、JVM timeout×10 都是各自生态约束的产物；gqt 的磁盘影子注入（SEE-1550 起；更早的内存注入被可达性缺口证伪）、常驻 CLI、自适应 ×2 是 GDScript/GUT 域的同语义重造。跨体系移植时先问"这是问题还是解法"——问题可移植，解法未必。
6. **预算协商与负面清单**：配置参数（警告阈值、超时系数）是每 run 的执行策略，不是 verdict 的身份成分——凡不改变"这个 mutant 是否已死"判断的东西绝不进缓存 key，否则调一次配置全库重跑。

## 4. 决策沉淀（D1–D7）

| 决策 | 定案 | 依据要点 |
|---|---|---|
| D1 差分粒度 | 顶层 func + 内部 class 黑盒 + module；lambda 归外层 func | 三方 Round 2 汇合 + KOL 实测（内部 class 方法级场景仅 1 例 0 方法，嵌套粒度 YAGNI）；粒度决策可逆，嵌套扩展为未来纯增量 |
| D2 header 差分语义 | header hash 只收非 func 顶层声明；header 变更 → 全文件重跑（单向保守） | "改一个函数触发全量重跑"会让差分自杀（H1 攻击成立）；单向防顶层 const 引用 func 的双向依赖拖死 func 差分 |
| D3 稳定 id | `<file>#<scope_id>#<n>`，id 仅为寻址提示；跨 run 正确性交全签名 (line, column, kind, original, mutated) + scope hash 双校验，漂移 = 告警 + 拒绝复用 + 降级重跑 | 文件全局 MNN 编号被"插入位移"反例击中；scope 锚定 + 全签名兜底是"可读寻址"与"不可伪造身份"的分工 |
| D4 差分跳过规则 | killed/suspect/invalid_mutant 复用；survived/timeout/timeout_pinned/run_error 永远重跑；默认开启，`--mutate-all` 退路；diff_skipped 逐条披露 | 照抄 clj sites-to-retry 语义；timeout_pinned 按 survived 同类处理防解除路径失效变永久毒条目（S2' 修补） |
| D5 timeout_pinned | streak ≥ 2 转独立降级档：永不并入 killed、不计 ok 门禁、持续可见；毒 run 守卫（≥50% 且 ≥5 条）挂起 streak | N=2 主持人裁决（gqt 域 timeout 已自适应放宽，3 只增加白付等待）；不进门禁防静默洗白 CI 判定 |
| D6 budget-on-retry | budget 按差分后 retry 数计；拒轮转（破坏 seq 寻址与差分固定基准）、拒默认重估（隐式第二披露面更差）；retry_total/executed/untouched_ranges 强制披露；resume key 负面清单 | 尾部饿死的出路是 P3 卡尺工具化，不是公平性轮转——为公平引入不可验证性不成立 |
| D7 P2/P3 顺序 | P3 卡尺先行（同时服务 P2 验收与饿死复核）；coverage 实测并行不阻塞；P2 验收 = covered verdict 集合一致 + uncovered 全显式 + 卡尺抽查（拒绝"全量严格等价"这一不可能成立的判据） | 覆盖率数值不进验收证据（机制正确性 vs 质量达标分离，owner-order L5） |

### 拒绝项与理由（定案 §六）

沙盒目录克隆（SEE-1420 以内存注入严格优于为由拒绝；**SEE-1550 反转**——per-worker 磁盘影子隔离重新采纳文件级隔离语义，理由与形态见 §1 L4 与 §2 ④）；单文件靶向（放弃多文件 worker 池优势）；Babashka 启动器（常驻 CLI 无冷启动问题）；源文件尾 manifest 注入；LCOV 外部格式（复用自家 JSON + provenance）；UB 默认 timeout-factor=10（JVM 抖动所迫）；timeout 判 killed（UB 语义，gqt 以 timeout=存疑 + pinned 降级链替代）；文件全局 MNN 编号（插入位移不稳定）；嵌套 scope 方法级粒度（本期，KOL 实测无场景）；lazy adopt 迁移器（复杂度买回收益恒零，S1 自攻撤销）；budget 轮转/默认重估（D6）。

### 演进留白（重启条件，定案 §五）

P5 常驻热 worker：scoped 单轮 GUT 均值 < 7s 成主流 / mutant 数 ≥200 成典型 / 启动税占比 ≥30% / GUT 提供同进程状态复位 API 且通过状态污染探针——触发其一再评估。风险主因是 Godot 引擎级状态泄漏（autoload/static var/ResourceLoader/scene tree）→ 假 verdict，代价不对称。header hash 逐条细化与嵌套粒度扩展同为纯增量演进位。

## 5. SEE-1564 增量：测量面与通道身份归位

- **可测量才可优化**：非 dry-run 输出新增 `stage_timings` 八阶段累计墙钟 + `rss_peak_mb`（本进程 VmHWM 高水位）+ `disk_delta_bytes`（`.qa-cache` 与 ext4 影子农场树增量）。单位级只披露本单元亲自执行的阶段，运行级在信封上合并父层编排与分片执行阶段；**同名阶段跨层语义不同，必须分层披露而非盲目相加**——`slot_sync` 即例：它是槽获取→归还全程，天然包含 `per_mutant`，槽位固定成本取其差。测量面只加不改、不参与 ok 门禁。
- **测量旋钮与默认零漂移**：`GQT_MUTATION_JOBS_CAP` / `GQT_MUTATION_POOL_MAX_SLOTS` / `GQT_MUTATION_BASELINE_IN_FARM` 均为 opt-in 测量通道；全 unset 时与既有默认路径逐位同构，且仅在 set 时披露。baseline-in-farm 不改变「真实仓 baseline 权威」（D5）的默认语义，只提供 FS 轴实验位；制备失败即降级回真实仓并如实披露生效值。
- **身份键必须与执行通道同源（D-1）**：manifest 与记录分属不同写入方时，键的解析必须走同一通道解析入口；否则差分复用静默失效——加速机制失效却不报警，是差分体系独有的风险形态。cold 注入为 no-op，修复不迁移任何旧键，A/B 跨侧隔离不变。
- **通道无关事实归一到 canonical 身份（D-2）**：coverage 行事实与执行通道无关，读/写两侧统一按 cold 身份落盘与查找；manifest/记录仍按通道隔离。原则：身份的每一维只在它真实影响该事实时才进入键——否则维度越多，误失配面越大、优化越容易被静默关停。

## 6. SEE-1571 增量：四条默认加速通道

- **零引用短路（E2）**：派生测试 glob 零命中时，全量 GUT 退路替换为「有意不执行 + stderr/summary 双披露」定终态。跳过的合法性来自判据面（gdself 闭包零测试引用），不是猜测；显式 `--tests`、dry-run、零位点与收集错误都不短路，多文件报告保留该文件记录。设计取舍：该文件不再提供全量质量证据，只提供零引用事实与披露。
- **成本感知分片（E6-5）**：`stage_timings` 归一为四键先验，单文件 run 收尾方单点原子写；串/并行估算只在小规模域（≤8 位点）内生效。域门是正确性/稳定性防线而非参数调优——慢槽或异常先验不得把大规模目标误降级，出域与无先验的 fail-safe 都是现行并行。决策线 stderr 全披露，0 值保留旧先验消除串行轮的逐轮翻转。
- **gdself 索引进程内复用（E6-4）**：规划相位按 project root 只读复用一份正向索引，进程结束即失效、零持久化。复用的等价锚是「多文件规划结果与逐文件构建逐位一致」；不把缓存身份引入 verdict 面。
- **prewarm 新鲜度证明（E1）**：跳过导入的唯一依据是「当前输入内容摘要 + `.godot` 整树输出封印 + 引擎链内容身份」三者与证书逐位一致。证书签发要求两次成功导入内容定点，导入失败/错误输出/树歧义/未知 importer/自定义插件/锁不可用一律不签发。keep sidecar 是非导入配置输入（字节入摘要、不入 provider 闭包、零输出合法），bare 启动器无法解析为具体文件时同样不签发。真实仓、baseline-in-farm 与普通 farm 的 baseline 执行根在启动前双绑定，失配先重签证/重建——加速只作用于可证明新鲜的导入，绝不把 mtime 或存在性当内容证明。

## 7. SEE-1587 增量：行级主真值与同轮 Coverage Store

- **行事实唯一主真值**：`test-attribution/7` 保存 per-test/per-script covered line sets、`line_to_tests` 反查与可插桩行面；file/function 边由行事实 + 源码 registry 派生，不再独立测量。同一轮插桩因此同时服务选面、CRAP 输入与 mutation prefilter，无需第二次 GUT。
- **模板与增量单源**：attribution prepcache algo 使用 `attr-line/1` 编码行级粒度，缓存读回连带 `block_map`；全量与增量共用 `_instrument_pair`。生产变更替换相关文件的行事实，测试变更按测试身份整体替换，派生视图与反查从合并结果重算。
- **执行完整性先于空面结论**：无 bundle、零测试或零探针且非 vacuous 都不是有效真值；合法空面必须有探针点火或真实 vacuous 证据。auto 模式对失效产物重建，显式旧 schema 产物 fail-loud，不把工具链失效消费成零引用假绿。
- **投影的身份边界**：`/2` 条目绑定 map schema、recipe pristine、目标文件 sha 与测试面摘要，另保留源码、tests_glob、binary/identity 校验。任一漂移只使该层失效并披露；所有层失效时不过滤，绝不把陈旧覆盖当成当前事实。
- **执行机制复用**：worker、共享 baseline、并行与 killed 证书差分仍按 chunk 工作；行级只改变 chunk 的测试集合签名。glob 进 resume key，升级或组面变化后自然重跑。显式 `--jobs 1` 串行仍使用文件级并集，是正确但收敛较弱的兼容边界。
- **验收 harness 不得假绿**：行级基准以 A/A 噪声带裁定 S2/S0 性能门，只有 killed/survived 参与 verdict 对账；run_error 等不可判定项单列排除且不凑 compared。中断/待续输出 `status=pending`、`ok=false`、RC=1，全部完成并通过完整性门后才给终判。

## 8. SEE-1589 增量：三项提速机制在真实目标可达

B 轮的目标不是「再优化一次」，而是解释并消除**机制在真实项目上结构性不可达**：三处缺陷都不是参数问题，而是判据域与世界不一致。

- **路由判据域（闭包谓词）**：旧引用图把注释与字符串中的 autoload/`class_name` 名字当成 compile-time 边，并对每个名逐文件跑正则（真实项目 20.6s/进程）；闭包从真实 34 文件膨胀到 487 文件，绝大多数目标恒判冷。定案是把「编译期可达」收窄为 token 级事实——只有真实标识符使用才成边。语义不变（autoload / GUT 域 / 场景持有者仍恒冷），但判据回到它声称测量的东西。
- **槽位复用域（平台分叉）**：旧实现只让 win64 走 warm 池，其余平台一律 fresh 农场——Linux 上「warm 复用」不是性能差，而是代码路径不可达且无披露。定案是 Linux/win64 同走一套 warm 池与分层新鲜度权威；平台差异只保留在池锁可用性（不可用才回退 fresh 并具名披露），不再以平台身份替用户做不可见决策。
- **摘要域（proof 与槽树不对称）**：prewarm 证书只在顶层排除 `.git`/`.qa-cache`，影子槽却在任意深度排除；嵌套的 `addons/godot_mcp/.git` 指针使每轮摘要必失配，形成 `proof-drift-persists` 与每轮整槽重建。gqt 自生成物（`.gqt-worker` / `.gqt_beacon_host*` / `.gqt-attr-select`）与重链临时文件同样污染槽摘要。定案是把两侧收敛到同一排除域，并让重链在成功路径恒清临时文件——证明只在它能证明的域内生效。
- **披露先于信任**：三项机制的每次决策都有机器可读 reason（`worker_channel` / `farm` / `prewarm` 块），会话致命后的实际降级态（多数腿已冷跑）不得继续报 worker。原则与 §3.4 相同：机制失效不可怕，静默失效才不可接受。
- **阶段全归因**：旧 `stage_timings` 只覆盖约 56% 墙钟，farm 制备、prewarm/import、路由扫描与规划不在账上。定案新增 `farm_provision` / `planning` / `route_scan` 阶段与 `stage_reconciliation`（墙钟 − 已归因 = 未解释；并发重叠以 `over_attributed_s` 显式披露），使「提速不见了」可以被定位而不是被估算。
- **A 面契约收敛**：有效选面统一由单一判别点给出（`line`/`fn`/`file`/`full`/`lines`/`mutation`/`explicit_tests`）；单文件对外恒为 flat 信封；`measure run` 区分「union 已认证」与「映射本轮可用」；全脸超时建议在到达预算上限后改指可执行的窄面路径，而不是回显同一个超时值。共同原则：**契约描述实际生效面，不描述调用者以为生效的面**。

## 9. SEE-1615 增量：严格选面、计划预览与受证加速

- **严格 per-test 选面**：D1 闭包降级被撤回。test 级 allowlist 只取命中行的 `line_to_tests` 身份与 `script_to_lines` 整脚本车道；稀疏行不向函数/文件扩面，`unattributed_files` 仅保留测量完整性披露，不参与选面。设计理由是避免用更宽测试面掩盖归因缺口；实际下发的 `test_filter.scope` 因而恒为 `line`。
- **route 单一权威**：父层首次解析并写入 identity/file_key 的 `exec_scheme` 是唯一权威，core setup、pre-baseline、slot 与 worker 注入只做比对。漂移必须在 baseline、缓存写入和引擎执行前以 `route_drift` 中止，防止同一 run 在两条通道身份间漂移。
- **同构只读计划**：普通 run 与 dry-run 都以 `execution_plan` 五组聚合既有决策；dry-run 再以 derived/observed/runtime 分区生成 `execution_plan_meta`，`plan_id` 只由 derived 决定。缺/旧 map 仅披露 `would_renew`、缺失项与成本，零 GUT/续新/import/census；计划 lint 不作运行门，选面 fail-loud 不被预览取代。
- **性能机制默认保守**：历史杀手排序默认 OFF、kill-bail chunk 默认 C=32，因为 A/A 与交错 A/B 未显示稳定超噪声收益；排序只影响首个杀手，不得改变 stable-id 最终 verdict。等价预剪枝同样默认 OFF，只接受三条有构造性证明的规则，在 stable-id 标定后剪枝并逐点披露，KOL 零命中必须如实报告。
- **事件化宿主等待**：direct-drive 与 worker 的 `end_run` 等待改为信号 + 一次性超时事件，回调 deferred 离开发射栈，main-loop 守卫改为单次超时。仅保留 worker req/STOP 文件会合的 10ms 服务轮询，因为跨进程文件系统会合没有一次性事件 API；超时、不可加载与 hung 仍走具名有界失败。

## 10. SEE-1615 §SPEC-PLANFIRST：plan → prepare → run

- **三段式单向流**：mutation 与 measure run 共用同一条 `plan → prepare → run` 流。plan 是只读静态穷查（硬预算 ≤10s），枚举 autoload 目标、tests preload/load、Godot 二进制、GUT addon、映射状态；problems 全部以 `{severity, code, evidence, fix}` 形态落 `plan.problems[]`，errors 阻断、warnings 披露不阻断。prepare 执行 plan 披露的工作：导入缓存、映射构建/增量刷新、基线预检、warm pool 准备。run 消费 prepare 产物。整条流以「盲跑 10-20 分钟后弹 run_error」为反面目标：plan 在 ≤10s 内把可静态发现的问题全部暴露。
- **dry-run 不再要求 map**：`--dry-run` 在缺/旧 map 时返回 `ok=true`、`summary.selection_mode=plan_only`、`summary.plan`（含 `problems[]`），不进入 prepare/run。既有选面 fail-loud 仅在 dry-run 要求枚举位点且 map 不可用时才触发；否则 preview 仅以 warning 披露续新成本。error 级 problems 以 `plan_blocked` 中止并附 `summary.plan`。
- **基线预检与红测解耦**：measure run 在插桩臂前跑一次同面无插桩 GUT 作为基线预检（`stage_timings.baseline_preflight`）。红测默认按名排除并以 `status=partial` + `excluded_tests` 披露（`measure: baseline_preflight RED — N failing pair(s) ... EXCLUDED by name ... mapping marked partial, run continues`）；显式开关 `GQT_MEASUREMENT_FAIL_ON_RED_BASELINE=1` 才改为短停。预检结果复用给双臂，跳过懒获取路径。
- **不耐受中断 + 声明草稿**：插桩臂观察到未插桩基线通过的 `(script, test)` 对失败时，以 `classification=suspected_instrumentation_intolerance` 中断，附具名失败对、基线证据、可直接保存的 `--intolerant-tests` 声明草稿（`{"tests":[{"name","reason","script"}], "coverage_limitations":[]}`）与两条选项（保存草稿 + `--intolerant-tests` / `GQT_MEASUREMENT_INTOLERANT_TESTS` 环境变量 rerun；或排查插桩）。中断语义不再以通用 `run_error` 收尾。
- **臂 `invalid_reason` 五类**：臂 invalid 不再归并成笼统 run_error；按优先级 `launch_failure > shard_timeout > unattributed_failures > new_failures > reconciliation_failed` 给出单类归因 + 对应证据块（`launch_failures` / `shard_timeouts` / `unattributed` / `new_failures` / `reconciliation_failed=true`）。invalid 臂不进入 union、不出分。
- **prepare 分段计时**：report `stage_timings` 增列 `instrument_prepare` / `baseline_preflight` / `gut_full_arm` / `gherkin_arm` / `planning` / `total`；同名阶段多次发生按求和累计，缺失阶段表示本轮未执行。
- **gherkin 臂默认暂停**：`gqt measure run` 默认不执行 gherkin 套件；report `gherkin_arm = "disabled_pending_atomization — restored after SEE-1619 (shared-process shards); env override GQT_MEASUREMENT_GHERKIN_DISABLED=0"` 具名披露，`stage_timings.gherkin_arm = 0.0`。恢复条件：SEE-1619 原子化落地后设 `GQT_MEASUREMENT_GHERKIN_DISABLED=0`。
- **`_roots_of` 项目根锚定**：变更文件相对路径先经 `anchor_to_project_root` 锚到 `--project-root`，再求首层目录并集。工程外路径或工程顶层文件触发到工程根的 fallback 时，stderr 具名披露 `measure: targets_root_fallback (<reason>) — target face widened to the whole project root`，禁止静默放大。

## 11. SEE-1631 增量：地图契约

地图（attribution map）从「mutation 的一个可选输入」变成每个项目唯一、自己判断新鲜度、既是选面来源也是判定真源的契约对象。接口契约见 [contract.md](contract.md) §13.7；本节只记录相对前文的决策反转，被取代的说法留在原章节作为谱系。

- **地图唯一，位置由代码决定**：取代「自动管理 + `--attribution-map` 显式只读映射」两形态。手动指定地图的入口（`--attribution-map` 及其别名 `--no-attribution-auto`、环境变量 `GQT_ATTRIBUTION_MAP`、`measure run --test-attribution-out`、`map-update` 的路径与手工增量参数）全部退役；每个项目一份 `.qa-cache/attribution-map.json`，对外只有 `status`（只读）与 `refresh`（prepare 专用）两个维护动作和一个只读取视图入口。Owner 裁定（2026-11-27）：map 在项目范围内唯一，不支持手动指定，位置由代码决定。§7 所述的「显式旧 schema 产物 fail-loud」形态自此不复存在。
- **prepare 自动续新，run 只读**（细化 §10 的三段式）：plan 是静态探测，只读报出地图状态与将执行的刷新；prepare 基本上就是地图更新，缺失或过期时自动续新，不要求 `--auto-prepare`；run 不续新、不重推导，任何漂移具名 fail-loud、零 mutant。会产生内容漂移的步骤（引擎重新导入等）必须排在 prepare 续新之前，次序因此固定为 import → map → baseline。
- **全量与增量之后地图都是最新可用的**：取代「增量产物不能用」的旧规则；「事件计数未重测」只作披露（`increment.event_counts_stale`），不再是可用性判据。
- **判定基线 = 地图 verdict 表**：取代 §2③「baseline 永远实测（判定语义）」与 §1 L5、L7 的实测前提（§2④「共享 baseline 快照」的共享原则不变，快照改为合成）。`test-attribution/7` 的 `test_verdicts` 是 mutation 判定的单一真源：地图新鲜时，跑 mutant 之前不再执行未插桩全脸基线或验证运行，判定用的基线快照由 verdict 表合成，红名差集、物理跳过与并行分片零改动消费。依据是三件事合起来保证 mutation 拿到的 verdict 可直接使用——两臂测试已原子化、建图时红的测试会被单独复跑分类且不进 mutation、地图过期由 prepare 自动续新。保留的是通道等价性证明而不是基线：R-C 重置、会话首腿 parity 门、周期 re-canary、失配整批作废。代价与残余：cold 车道没有 parity 腿，「map 说红、实跑绿」只会少杀、不会假杀；自适应超时失去实测锚，回落 `--timeout`；`GQT_MUTATION_BASELINE_SOURCE=cold` 保留为显式回退。
- **失配即整批作废**（升级 §8「披露先于信任」）：map 源下 parity 门失配不再「降冷继续」，而是以 `baseline_map_mismatch` 具名 fail-loud，不交付任何 mutant 判定。基线来自地图时，失配意味着判定真值与实跑分歧，继续执行只会产出批量假 kill；负对照只在 fixture 内构造，四个选面入口同此。
- **身份口径统一**（补充 §7「行事实唯一主真值」）：地图里的测试身份是完整 `res://` 路径，basename 只是「选哪些脚本来跑」的入口；同名碰撞按完整脚本路径消歧并披露（`identity_collisions`）；gherkin 身份的第二段是编译测试名而不是 scenario 名，增量腿的判定回写因此按与身份段同一命名空间的失败名逐名进行。原则同 §8「路由判据域」：按名比对的两侧必须取自同一命名空间，否则「永不相等」会被误读成「全部通过」。
- **新鲜度是对账不是猜测**（细化 §8「分层新鲜度权威」）：地图自己判断新鲜——环境 / 配置面比 recipe 与工具链哈希，内容面比文件指纹全集与测试面；可定位的漂移走增量，不可定位的漂移具名全量，原因进输出或地图台账。建图宇宙由范围规则文件 `.gqt-scope.json` 决定，从根上取消「地图外产品代码」这一类别。
- **默认双臂，建图入口不再前置基线**（取代 §10「gherkin 臂默认暂停」与「基线预检与红测解耦」）：原子化完成后 `measure run` 缺省即执行 gherkin 套件，`GQT_MEASUREMENT_GHERKIN_DISABLED=1` 只是诊断回退，旧名 `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` 只要被设置即具名失败。映射构建也不在插桩臂前跑未插桩基线（SEE-1631 §SPEC-019）：既有失败由臂内懒获取的基线按名吸收并标 partial，只有新增失败门控臂；`GQT_MEASUREMENT_FAIL_ON_RED_BASELINE=1` 从「跑臂前短停」改为「建图后拒装带红证据的地图」。原则同 §8「阶段全归因」：不为尚未发生的红预付一次全脸运行。

## 12. SEE-1654–1659 增量：地图续新决策表与失败语义

接口契约见 [contract.md](contract.md) §13.7；本节记录相对 §11 的决策反转与沉淀下来的结构原则，被取代的说法留在原章节作为谱系。

- **预言与动作同源（决策 26）**：取代「`status` 与 `refresh` 各自判断」的多点决策。一份因素报告 → 一张规则表（`mutation/map_plan.py::decide`）→ 一个二维计划对象（GUT 臂 × feature 臂各自取动作）；`status` 只渲染计划，`refresh` 只按计划分派执行器，增量腿不决策。原先分散在五处的决策点（status 前缀判断、计划动作、续新阶梯、臂级闸、CLI 抽原因）收拢为一处，早退链、异常回退与阶梯末尾的兜底一并删除——决策 24「不加防线」：把结构改对，而不是再加一道门。候选原因先算齐再仲裁，校准优先于 feature 超限、GUT 侧回退优先于 feature 侧。
- **两臂各取动作（决策 20 / 25）**：feature 臂自己的因素不抬升 GUT 臂。feature 修改 / 新增只重跑该 feature，删除只清身份与边；feature 面需要全量时只重建 feature 臂（`gherkin_arm_full:`），周期校准才两臂。一臂自己红自己记 invalid，不牵连另一臂，禁止用「退回两臂全量」兜底。
- **产物不变量 I1–I9**（机器可查）：I1 `arms_state.gherkin` 出场即 9 键、由单一装配函数产出（全量与增量共用，两臂同一张表）；I2 `state=invalid` ⇒ 边与 `gherkin://` 判定行不出场（`disabled` 占位臂例外：边出场但为空）；I3 判定行重跑键按腿账 `failing_tests` 逐名重算、未重跑继承、删除剔除、新 feature 身份补表；I4 `feature_sha256` 为本轮计划面的盘上值（腿失败时仍前进，地图回到新鲜）；I5 recipe 级三键逐字节拷贝基线、内容级绑定按实测面前进；I6 `increments_since_full` 两臂全量归零、增量管线一律 +1（含臂级全量——清零会让 GUT 校准被无限推迟）；I7 装填失败旧图字节不变、增量管线的视图构造先于 `os.replace`；I8 臂级全量 = 整臂替换（键集 = 盘上键集；删除键触及基线臂的合并为空不回落继承）；I9 feature 分类键集 = `arms.gherkin` 的 feature 键 ∪ `feature_sha256` 的键。
- **不可定位的变更具名失败，不猜失效面（决策 28，A-14）**：取代 §11「不可定位的漂移具名全量」。真·归不了类的变更（盘上但不属于测试 / feature / 生产内容 / 生产 `.gd`，或路径在项目根之外）算不出失效面，两臂全量只是把「不知道影响什么」包装成「已重建」——`would_refresh="error"`、零续新 / 测试执行进程、地图字节不变。同理两个分类缺口归位：新增非脚本生产内容 → `content_new` 具名全量，删除无触达的生产 `.gd` → `prod_removed` 增量；两臂都不认识的删除走零副作用车道。
- **「没跑成」不是「测试红」（决策 28，§SPEC-047）**：取代 GUT 增量腿「不可归因 → 保守整脚本红」。重跑脚本拉不起来、解析不出失败名、或零执行证据，说明这一轮续新没有测到任何东西——续新作废（具名失败、地图字节不变），修好后下一次自动重做；把没跑成记成红是用伪造的判定行掩盖工具链问题。超时是另一种语义：按名排除、旧行事实与判定继承、命令成功。判定表只记「跑成了」的结果。feature 腿一侧保持「腿失败 = 臂 invalid + 具名原因」（决策 25），决策 27 原提的「改保守记红」不做。
- **不插桩对照下沉到增量腿（决策 27 / 28，§SPEC-050）**：§10 的「不耐受中断 + 声明草稿」原本只在全量建图路径成立。增量腿出现红时不直接记真红，先对红的那部分做一次不插桩对照——对照绿记 `suspected_intolerant` 并附草稿，对照红保持红，跑不出来保持红并具名披露。判绿必须有执行证据（零执行的 rc=0 不算对照通过）、只认本轮 GUT 重跑面里的脚本身份——两条律分别来自 HIGH-N1 的两半（零执行判绿、作用域泄漏），根因都是「按名比对的两侧不在同一作用域」，与 §11「身份口径统一」同一条原则。
- **臂 invalid 要让调用方看见（决策 27，O-6 / O-1）**：feature 臂 invalid 时地图照常更新（决策 25 的产物形态），但 `map-update` 报失败（`ok=false`、exit 1，写明臂 / 步骤 / 原因 / 地图已更新）——「碰到什么问题都要 fail loud」；本次未续新的 `already_fresh` 输出不变。坏地图（坏 JSON / 旧 schema）按创建原子重建、不留底：`status` 早已预言 `create`，留底从未落地，Owner 裁定不要。
- **跑 mutant 前零验证运行（决策 22）**：cold 车道曾为堵假 kill 加过一道 parity 预检（C3-R29），Owner 裁定撤销并回退（C3-R30）——假绿概率微乎其微，不值得让每个 cold 目标在第一个 mutant 前多跑一遍全量测试。§11 的口径因此不变，但残余是双向的：cold 车道「map 说红、实跑绿」少杀、「map 说绿、实跑红」假杀，都不具名拒绝；负对照只在 worker 通道既有的首腿预检上成立。
- **轮数是旋钮而不是默认（决策 28，§SPEC-051）**：feature 臂默认只跑一遍（旧默认 3 遍退役——Owner 批准的唯一默认行为变化），`--gherkin-adaptive` 打开后连续两遍命中行集并集不增长即停，`--gherkin-repeats` 只是上限。两臂全部临时目录的删除统一为「正常删 → 恢复写位后强删 → 仍失败具名报」。
- **「新鲜」的含义**：新鲜 = 地图已对当前树做完处置（含负结果），不等于两臂都 valid。feature 臂 invalid 且地图新鲜时零漂移不自发重试，恢复触发是下一次 feature 面发生需要重建的变化；项目自带的校验钩子（如 KOL 的 `project_checks.gd` 台账一致性检查）把新 feature 拦下时，这同样是 fail-loud 而不是工具缺陷。

## 13. SEE-1679 增量：GUT 执行层叶包 `gutexec`（SEE-1658 总计划 M3）

Mutation 里「找引擎、拉引擎、跑 GUT、读结果」的通用能力，自 SEE-1679 起物理迁到独立叶包 `src/godot_qa_toolkit/gutexec/`：只搬代码，不改行为。§2 ④ 的标题与图保留原模块名作谱系，其中 `mutation/{inject,godot_gate,gutrun,prewarm_proof,worker_session}.py` 与 `gherkin/isolation.py` 这些纯转发模块已随 SEE-1706 M8 删除（见本节末「M8」）；执行层的现位置以本节为准。执行语义不变：冷通道仍是权威结果，worker 通道的路由与等价门、kill 判定取失败名差集都照旧。变异体的生成、判定、击杀即停、跳红、断点续跑，以及路由与等价门的语义仍留在 `mutation/`。

- **依赖方向只有一个**：叶包不 import `mutation` / `measurement` / `gherkin` / `coverage`，运行时也不回指它们，只依赖标准库与 `godot_qa_toolkit.digest`。业务包消费叶包，叶包不回指业务包。
- **只搬代码，调用点随后分批迁**：M3 只搬代码，不改调用点。SEE-1704 M6 把查版本 3 处与导入 2 处的直接拉起改为调用 `engine.run_godot`；SEE-1705 M7 迁建图原语与常驻 worker 的拉起，Gherkin 的 4 处不迁，结果见本节末「M7：调用点迁移结果」。Mutation 的冷通道外壳（`mutation/runner.py` 的 `_run_gut_on_project`）与常驻通道（同一个 `WorkerSession` 类，经叶包取得）照旧。M3 时 `cli.py`、`projectroot.py`、`timing.py`、`fsprobe.py` 仍从旧位置导入；SEE-1706 M8 后 `cli.py` / `timing.py` / `fsprobe.py` 改从 `gutexec` 导入，`projectroot.py` 经保留的 `mutation.shadow` 再导出取 `require_import_cache`。

### 模块落点

| 模块 | 承载 | 原位置 |
| --- | --- | --- |
| `engine.py` | 启动层：二进制解析链（`godot_command` / `detect_binary_kind` / `godot_project_path` 等）、真实拉起原语 `spawn_godot`、查版本与导入用的同步拉起原语 `run_godot`（SEE-1704 M6 新增）、常驻 worker 的拉起原语 `spawn_resident_worker`（SEE-1705 M7 从 `resident.py` 并入；三个拉起原语各挂一条统一层拉起账记录，实现与开关在私有模块 `_launch_ledger.py`，开关 `GQT_G6_LEDGER` 不在时零写入）（`src/` 内直接创建 Godot 进程的代码只允许出现在这个文件，另有一处具名豁免，由静态 lint S8 守住）、per-process `user://` 隔离与临时文件登记、跨进程并发闸 `GlobalGodotGate`、一次性 HOME/XDG/TMPDIR 隔离 `isolated_godot_env` | `mutation/inject.py`、`mutation/godot_gate.py`、`gherkin/isolation.py`；`run_godot` 取代的直接拉起原在 `gutexec/_prewarm.py`（2 处）、`measurement/recipe.py`、`mutation/identity.py`、`projectroot.py` |
| `workspace.py` | 影子槽克隆原语（`create_slot`，hardlink COW，`.godot` 整树实拷贝）、导入缓存判据 `require_import_cache`、`.godot` 新鲜度哨兵、执行工作区 `Workspace`（`real` / `slot`） | `mutation/shadow.py` 的建槽段 |
| `_prewarm.py`（私有，经 `workspace` 再导出） | 导入预热与新鲜度证明（`prewarm_with_proof` / `reissue_after_drift` / `guard_baseline_root`） | `mutation/prewarm_proof.py` |
| `cold.py` | 冷通道：`Selection` → GUT argv、`run_once`、tail 组帧；建图腿的原样参数通道（`raw_gut_args`，SEE-1705 M7） | `mutation/runner.py` 的 `_gut_extra_args` 与 `_run_gut_on_project` 本体 |
| `parse.py` | GUT 输出判定原语：launch-failure 甄别、失败名与脚本限定失败对的解析、执行账 `script_evidence`、Run Summary `Totals` 计数 | `mutation/gutrun.py` |
| `resident.py` | 常驻会话 `WorkerSession`（spawn 一次、逐腿 run、致命即死；SEE-1705 M7 起拉起调 `engine.spawn_resident_worker`，本模块不再创建 Godot 进程）；标准会话形态 `ResidentSession` 的定义体在私有 `_resident_std.py`，经本模块再导出 | `mutation/worker_session.py` |
| `host_gd.py` | 引擎侧宿主 GDScript 常量 `WORKER_HOST_GD` / `SEQUENTIAL_RUNNER_GD`、宿主与 Python 之间的 marker 协议、顺序执行旋钮 | `mutation/worker_session.py`、`mutation/directdrive.py`、`mutation/killbail.py` 的协议面 |
| `types.py` | `Selection` / `RunRequest` / `RunResult` / `LegSpec` / `RoutePolicy` / `EquivalenceGate` / `LegsResult`、仅落位尚无消费者的 `LegResult`，以及错误族 | 新增 |

`shadow.py`、`shadowpool.py`、`beacon.py`、`killbail.py`、`directdrive.py`、`worker_channel.py` 仍在 `mutation/`：目标重链、warm 池新鲜度、beacon 宿主、kill 即退语义、cold 直驱宿主模板、路由与等价门的判定语义都没有搬。

### 三个入口

| 入口 | 做什么 | 约束 |
| --- | --- | --- |
| `run_once(request)` | 冷通道：一次进程跑一批 GUT，结果是权威的 | argv、env、闸锚与 tail 组帧与搬移前一致。缺省把腿超时映射为 `RunResult(status="timeout", rc=None)`，rc=0 且没有 GUT 测试流证据映射为 `not_run`；`raise_on_timeout=True` 时 `TimeoutExpired` 原样上抛，Mutation 的旧外壳走这一档。SEE-1705 M7 起带 `raw_gut_args` 的请求走原样参数通道，见本节末 |
| `open_session(workspace, leg_timeout_s=600, env_extra=None, godot_bin=None)` | 在槽工作区上开常驻会话，返回 `ResidentSession`：`run(request)` 逐腿执行，`close()` 收尾，支持 `with` | 只接受 `Workspace.slot`，在真实根上开会话抛 `ResidentSlotRequiredError`；带插桩钩子的请求拒绝常驻 |
| `run_legs(workspace, selection, legs, policy=None, equivalence=None, timeout_s=600, env_extra=None, session=None)` | 统一入口：逐腿按能力路由、过等价门，被拒的腿回退冷通道；返回 `LegsResult`（`legs` / `transports` / `gate_events`） | 路由权威与等价门都经回调注入，叶包自己没有路由语义 |

输入 `RunRequest` 的主要字段：`project_root`、`selection`、`timeout_s`、`env_extra`、`pre_run_scripts`（spawn 前按顺序调用的插桩钩子）、`extra_argv`（追加在 `-gexit` 之后）、`isolation`（`None` 继承宿主 env；`"fresh"` 为一次性 HOME/XDG/TMPDIR，退出即毁；其余取值抛 `UnknownIsolationModeError`）、`gate_root`、`label`、`raw_gut_args`（原样 GUT 参数，SEE-1705 M7；非 `None` 时走原样参数通道，见本节末）。`spawn` / `command` / `project_path` / `gate` 是接缝注入口，缺省取 `engine` 的权威对象，Mutation 外壳靠它们让旧命名空间上的补丁继续生效。

输出 `RunResult` 的主要字段：`status`、`rc`、`tail`、`stdout`、`stderr`、`elapsed_s`、`transport`（`cold` / `resident`）、`source`（`text` / `structured`）、`tests_ran` / `pass_count` / `fail_count`、`failing_tests`、`failing_pairs`、`executed_scripts`、`evidence`。字段全集以 `gutexec/types.py` 为准。

- **`status` 七态**：`passed` / `failed` / `timeout` / `launch_error` / `run_error` / `not_run` / `gate_wait_timeout`（冷通道等槽超限：引擎未拉起、`rc=None`，不计通过，SEE-1720）。
- **计数只认权威源**：冷通道取 GUT Run Summary 的 `Totals` 块，常驻腿取结构化回报。冷通道的汇总块缺席时 `tests_ran` / `pass_count` / `fail_count` 为 `None`，`evidence.summary_present` 为 false，不用文本猜数。

入口与投影的行为钉在 `tests/unit/test_gutexec_*_see1679.py`。

### 选面投影：`Selection` 在冷、常驻两侧

`Selection(tests_glob, scripts, recurse)` 是冷 argv 与常驻请求的共同投影源。两侧的约定是**要么跑同一集合，要么冷通道具名拒绝**，不留静默分歧。具名拒绝抛 `ColdSelectionUnsupportedError`，发生在 argv 投影期，先于插桩钩子与引擎拉起。

| 选面 | 冷通道（`gut_cmdln` argv） | 常驻通道 | 结果 |
| --- | --- | --- | --- |
| `tests_glob=None`（full 审计面），`recurse` 为 `None` 或 `True` | `-gdir=res://tests/ -ginclude_subdirs` | 递归 | 等价；不读项目配置 |
| `tests_glob=None`，`recurse=False` | 具名拒绝：审计面恒递归是单源契约（SEE-1623 H1），降为非递归会收集到 0 个脚本 | 非递归 | 冷通道拒绝 |
| `tests_glob` 是目录，`recurse=None` | `-gdir=<dir>`，是否递归随项目 `.gutconfig.json` 的 `include_subdirs` | 读同一份配置、同一条规则（缺失或非法按 false） | 等价；项目配置是这一格的输入 |
| `tests_glob` 是目录，`recurse=True` | `-gdir=<dir> -ginclude_subdirs` | 递归 | 等价；命令行旗标压过项目配置 |
| `tests_glob` 是目录，`recurse=False` | 具名拒绝：GUT 9.6 没有强制关闭递归的旗标，不追加旗标时递归与否由项目配置决定，开了 `include_subdirs` 的项目（KOL 即是）会跑出递归集合 | 非递归 | 冷通道拒绝；与项目配置为真、为假还是缺席无关 |
| `tests_glob` 以 `.gd` 结尾 | `-gdir=res://tests/ -gselect=<词干> -ginclude_subdirs` | `add_script` 精确执行 | 等价；`recurse` 两侧都不消费 |
| `scripts` 恰有一个 `.gd` | 同上；`tests_glob` 不消费 | `tests_scripts=[…]`，宿主逐脚本 `add_script` | 等价；`recurse` 两侧都不消费 |
| `scripts` 有多个，或唯一的脚本不是 `.gd` | 具名拒绝：`-gtest` 装满收集结果后仍全量跑，多脚本精确面冷通道表达不了 | `tests_scripts=[…]` | 冷通道拒绝 |

- **27 格逐格有测试**：三种 `tests_glob` 形态 × `scripts` 空 / 单 / 多 × `recurse` 三态共 27 格，16 格等价、11 格具名拒绝。`tests/unit/test_gutexec_selection_contract_see1679.py` 在冷侧断言最终 argv 或具名拒绝且零拉起，在常驻侧断言下发值；改投影规则要同一 PR 改它。
- **`scripts` 非空即权威选面**：此时 `tests_glob` 两侧都不消费。
- **同名词干是既有边界**：`-gselect` 按 basename 过滤收集结果，工程内同名词干不唯一时冷通道可能选中多个物理脚本。`RunResult.executed_scripts` 的脚本头集能区分这种情况。

### `run_legs` 的路由规则

- **硬路由冷通道**：带 `pre_run_scripts` / `extra_argv` / 腿级 `env_extra` / `isolation` 的腿恒走冷通道。插桩 sink 要等进程退出才排空，常驻进程在腿间不析构；引擎 env 与隔离形态在常驻 spawn 时定死，不能逐腿改写。这些字段在冷腿上原样生效，不被静默丢弃。
- **路由权威经回调注入**：`RoutePolicy.allow_resident(spec)` 未注入或未放行即冷，缺省 fail-closed。`route_target` 等路由语义仍在 Mutation。
- **等价门经回调注入**：`EquivalenceGate.before_resident` 返回原因串，本腿就回退冷通道，原因进 `gate_events`；`after_leg` 的否证事件如实回传，窗口作废等处置归调用方。
- **会话生命周期**：缺省在首条常驻腿上惰性开会话，会话级 env 取公共 `env_extra`；任何退出路径（含腿异常）都保证 `close()`。注入 `session` 时由调用方持有生命周期，它必须开在同一个 `Workspace` 上，否则抛 `WorkspaceMismatchError`；这时公共 `env_extra` 只对冷腿生效。
- **闸锚**：冷腿锚 `workspace.gate_anchor`，即显式 `gate_root`，否则真实仓根。

常驻会话对承载不了的请求字段同样具名拒绝，不静默降级。带插桩钩子（`pre_run_scripts` / `extra_argv`）抛 `InstrumentedLegColdOnlyError`；`isolation`、逐腿 `env_extra`、与 `open_session` 不一致的 `timeout_s` / `gate_root` / `project_root`、非缺省宿主脚本、原样参数 `raw_gut_args`（SEE-1705 M7，出路是冷通道）抛 `ResidentUnsupportedRequestError`。出路写在异常消息里：`open_session` 会话级注入，或改走冷通道。

### 旧位置兼容面（SEE-1706 M8 后）

M8 前旧位置曾全部保留（`sys.modules` 指向或按名再导出）。M8 按 Owner 裁决 D-001 把六个纯转发模块一次删净，并把 `src/`、`tests/`、`benchmarks/` 里按旧名字的导入与补丁目标改指叶包定义模块——只动导入语句与补丁目标字符串，既有断言行零改动。删除后的现状：

| 旧位置 | 现状 |
| --- | --- |
| `mutation/inject.py`、`mutation/godot_gate.py`、`mutation/prewarm_proof.py`、`mutation/worker_session.py`、`mutation/gutrun.py`、`gherkin/isolation.py` | **已删除**。旧名字引用数为 0（AST 清点脚本 `tests/integration/check_see1706_old_names.py`）；M3 为转发模块落的兼容面钉改写成「旧名字不可导入」的反向钉 |
| `mutation/shadow.py`、`mutation/killbail.py`、`mutation/directdrive.py` | **保留**（带变异域逻辑，只是顺带再导出叶包成员）：`shadow.py` 再导出建槽/新鲜度/`SlotProvisionError`，`killbail.py` 再导出宿主协议常量，`directdrive.py` 再导出 `SEQUENTIAL_RUNNER_GD`；异常仍是同一个类对象，旧命名空间补丁点照常生效 |
| `mutation/runner.py` 的 `_run_gut_on_project` | 3 参外壳留在原处。它调用时读取本模块的 `spawn_godot` / `GlobalGodotGate` / `godot_command` / `_godot_project_path` 与模块级 `_ACTIVE_*`，经 `RunRequest` 注入 `gutexec.cold.run_once`。`runner._gut_extra_args` 是同名转发 |
| 常驻接缝命名空间 | `mutation/worker_channel.py` 导入时经 `bind_channel_namespace` 主动注册自己；`gutexec.resident` 读 `time` / `subprocess` / `GlobalGodotGate` 时经它解析，钉在 `worker_channel.*` 上的补丁继续生效。SEE-1705 M7 起 `WorkerSession.start` 的 `Popen` 在 `engine.spawn_resident_worker`，接缝命名空间的 `subprocess` 只剩 `_stop_engine` 取 `TimeoutExpired` 用。没有注册方时回落叶包自己的权威对象 |

`mutation.inject` 与 `mutation.godot_gate` 曾合一（同一个模块对象）的兼容面随删除消除；后续不要新增依赖旧别名关系的交叉补丁。

### M7：调用点迁移结果（SEE-1705）

| 调用点 | 结果 |
| --- | --- |
| 建图原语 `measurement/shadowio.py` 的 `_run_one_gut` | 保留名字、签名与返回形态，做适配器：内部调 `gutexec.cold.run_once`，经 `RunRequest.raw_gut_args` 走**原样参数通道**。8 处调用点（`diagnose.py` 2 处、`arms.py` 2 处、`increment_runner.py` 3 处、`orchestrator.py` 1 处）的调用表达式一行不改。带插桩钩子的建图腿照旧不走常驻 |
| 常驻 worker 的拉起（原在 `gutexec/resident.py` 的 `WorkerSession.start`） | 并入 `engine.spawn_resident_worker`，是 `engine.py` 里的具名原语。`Popen` 收到的 argv、cwd、环境变量、stdout、stderr、text 与拉起时机不变；`Popen` 抛出的异常原样上抛，不转成 `BinaryConfigError` |
| Gherkin 的 4 处（`run.py`、`suite.py`、`addon.py`、`mutate_runner.py`） | 不迁，总计划定案。M7 时 `spawn_godot` 仍直接从 `mutation.inject` 这个旧名字拿到；SEE-1706 M8 起这 4 处的 16 行导入改指叶包定义模块（只换导入路径、拉起点不动，见本节末「M8」），静态 lint S8 的豁免清单只剩 `gherkin/mutate_runner.py` 的 `_spawn_worker` 一条 |

- **原样参数通道只给建图腿。** `raw_gut_args` 非 `None` 时，`run_once` 跳过标准入口的两样东西：导入缓存前置 `require_import_cache`，以及把 `Selection` 投影成 GUT 参数。调用方给的 GUT 参数原样透传，`--path` 仍是原始路径，参数里自带 `-gexit` 的形态也照旧；`env_extra=None` 继承进程环境。输出不做执行账与 Run Summary 计数解析，适配器只消费 rc、stdout、stderr。标准入口（`raw_gut_args` 为 `None`）对既有消费者的契约不变。
- **适配器保住旧命名空间的补丁点。** `_run_one_gut` 调用时读取本命名空间的 `spawn_godot` / `godot_command` / `GlobalGodotGate`，经 `RunRequest` 的接缝注入口交给执行层；钉在 `measurement.shadowio.*` 上的补丁继续生效。
- **常驻会话不承载原样参数。** 带 `raw_gut_args` 的请求进常驻会话具名拒绝，零拉起。
- **每次拉起都有账。** `engine.py` 的三个拉起原语每次拉起留一条带发起模块的记录，供运行态门 G6 对账；测试侧 `tests/support/real_godot.py` 与 `tests/support/replay_seam.py` 原先直拉引擎的 3 处改经 `engine.run_godot`。门与聚合行见 `docs/testing.md`「运行态门：standalone」。
- **旧位置转发模块（M7 时）还在。** M7 这一轮只迁调用点，六个纯转发模块尚未删；删除与形状扫描器的复查由 SEE-1706 M8 收口（见本节末「M8」）。

迁移前后的等价证据：拉起面钉 `tests/unit/test_see1705_launch_surface_pins.py`（同一份在基点 `ff8623f` 与交付头上都通过，钉 argv、`--path`、cwd、环境变量、超时、闸根与拉起次数）；KOL 副本上冷、常驻两通道的拉起次数与逐变异体判定集前后一致。

### M8：`gqt gut run` 与转发模块删除（SEE-1706）

M8 在统一入口外新增一级命令 `gqt gut run`（契约见 [contract.md](contract.md) §4.6，用法见 [runbook/gut.md](runbook/gut.md)），并收口转发模块。

- **新增一级命令 `gut` + `run`**：`tool` 恒 `gut.run`；`gut run` 是 `run_legs` 与 `open_session` 在 `src/` 里的第一个消费者。选面省略 `--tests` 即 full 审计面（`res://tests/` 递归）；脚本排序后均衡切 `min(jobs, 脚本数)` 片，`--jobs` 缺省 `max(2, cpu//2)`。单片且冷通道可表达时走冷通道（真实根 + 一次性隔离，argv 与原生 `gut_cmdln` 同形，对拍锚），其余每片各建一个影子槽 + 常驻会话。命令处理器在 `gutrun.py`（`cli.py` 只留注册行），选面判据单源是 M8 自 `measurement.classify` 零行为搬移到叶包的 `gutexec/face.py`。
- **判定面四处修复**（都在执行层）：常驻计数改测试级口径（宿主新增测试级字段，标准会话投影优先取，mutation 的既有断言级字段不动）；腿级超时映射 `timeout` 而非 `run_error`；常驻零测试片改判 `not_run`（不记成通过）；运行证据匹配先剥 ANSI（冷通道不再因 ANSI 前缀假判 `not_run`）。
- **六个纯转发模块一次删净**：`mutation/{inject,godot_gate,gutrun,prewarm_proof,worker_session}.py` 与 `gherkin/isolation.py`。Gherkin 4 个文件的 16 行导入随 D-001 裁决换路径、拉起点不动；`src/`、`tests/`、`benchmarks/` 的旧名字引用清点到 0，改写只动导入行与补丁目标。`mutation/{shadow,killbail,directdrive}.py` 因带变异域逻辑而保留。
- **形状扫描器复查**：`tests/integration/check_see1594_shape.py` 对 `facade_module` 条目取 `lines`/`limit` 会 `KeyError`（违规反而报不出来），M8 修到能报出；扫描域并入 `gherkin`、`gutexec`；`facade_module` 违规为 0，文件/函数尺寸违规相对基点零新增。扫描器不接进 pytest 或 CI。
- **槽的硬链接边界**：`gut run` 复用影子槽克隆原语。新建与删除不穿透，**原地改写真实仓已有文件会穿透**（Owner 2026-12-06 裁决 A，只披露、不改槽机制；修复归 SEE-1708），契约 §6 与 runbook 写明该边界。

## 14. SEE-1691 增量：续行位点归属、冷通道同组分片与行寻址复用

本节记录三项只改可达性与吞吐、不改判定语义的增量，以及一条测量范围的边界。接口契约见 [contract.md](contract.md) §4.3 与 §13.9。被取代的说法（§1 L7、§2 ② 与 §3.3 的「卡尺绕过差分复用」）已在原处改正；§7「行级只改变 chunk 的测试集合签名」自此不再完整——冷通道的行级分组还改变 chunk 的粒度。提速幅度随目标形态与位点规模而变，本文不给估算。

- **续行位点在消费侧折叠**：行级覆盖按语句起始行记录，变异位点却可以落在多行语句的续行上（多行字典、调用参数、跨行布尔条件）。这类位点按自己的行号在 `line_to_tests` / `script_to_lines` 里查不到，默认路径于是恒判 `uncovered`——不是测试没覆盖，而是比对的两侧不在同一个行号空间。定案是折叠消费侧、不展开语句覆盖：默认行级分组、coverage 前置过滤与卡尺的行级测试面三处，取行事实之前先把位点行折叠到所在语句的起始行。重建地图解决不了这件事——全量与增量建图用的是同一份插桩，行事实的键不会变。原则同 §11「身份口径统一」：按行比对的两侧必须取自同一命名空间。
- **折叠目标与插桩同源**：只有插桩会为其产出行事实的语句才参与折叠（`registry.lines` 的可执行语句面），嵌套时取最内层包含该行的语句，保证折叠后的行在地图里可查。插桩、地图 schema、行事实与 CRAP 覆盖口径都不变；stable id 与全签名五元组保留原位点行列，resume key 不随之改变。取舍同 §5「身份的每一维只在它真实影响该事实时才进入键」：折叠是查表手段，不是新的身份维度。
- **归属不了就具名**：不在任何可执行语句 span 内的行保持既有的无映射语义——默认路径按 `uncovered` 标记、不执行，卡尺照常执行并披露 `no_mapped_tests`——不静默判 covered，也不静默丢弃。默认行级编排路径以 `summary.site_fold = {folded_lines, unattributable_lines}` 披露折叠映射（只列非恒等项）与不可归属行；卡尺报告（实跑与 dry-run 预览同）把同一映射放在 `summary.test_selection.folded_lines`，不带 `site_fold`。读不到源文件时折叠退化为恒等并在 stderr 具名。
- **冷通道同组按 mutant 分片**：行级选面按测试集签名分组，一组一个 chunk，有效并发因此被签名组数钳住——单签名组的目标恒串行。SEE-1691 起冷通道（`cold-shadow/1`；身份包未解析时按冷语义处理）的组内按 mutant 均分切片，片数 = `min(有效 jobs, 组内位点数)`；分片继承组的 glob、allowlist、store 键与身份包，位点零重叠，per-id 条目写无竞态（§2 ⑤）。`worker-reset/1` 目标不拆分：常驻会话在一个进程内逐腿执行，拆组只会改变它的调度。autoload / 场景链目标恒走冷通道是 SEE-1550 的安全门（§8「路由判据域」），分片只让冷通道内部并行，不放宽路由与 worker 资格。卡尺路径仍是串行单任务，不受 `--jobs` 影响。
- **只动吞吐，不动判定**：分片不改变 kill 判定（失败名差集）、判定基线与复用规则；同一批位点在不同 jobs 下 verdict 逐 id 一致。原则同 §3.2——加速以不产生假绿为前提，这里更进一步：调度变了，任何位点的 verdict 都不能变。
- **`jobs` 与 `chunk_slices` 分列**：`jobs` 是真实有效并发（`min(请求 jobs, chunk 数)`，多文件信封与逐文件 summary 同口径）；`chunk_slices` 是组内分片后的总片数，可以超过进程池的 worker 数，多出的片排队。`jobs_limit_reason` 只在可调度单元数小于请求 jobs 时披露：单元数等于签名组数时为 `selection_groups`，组内分片后按位点数钳制时为 `mutation_sites`。这是 §3.4「信息不披露 = 优化不合法」在调度上的落点——不拿片数冒充并发。
- **行寻址走差分，单 id 强制重跑**：`--lines` 与紧凑地址 `<file>.gd#<lines>` 在 v2 manifest 在场且未带 `--mutate-all` 时，与串行路径共用同一 `plan_diff` 和同一 killer 证书校验；复用位点逐条 id 披露 `diff_skipped`，header / scope / 完整签名 / killer 证书任一失效即重跑。`--mutation <id>` 保持强制新执行，与 `--lines` 同传时同样重跑。两种卡尺都仍绕过 coverage 前置过滤。取舍同 §3 的「哈希换算力」与「差分保真」：已有结论的位点不重跑，未证明的存活永不缓存；单 id 复核的意义就是重新执行，所以它不进差分。dry-run 的预估与实跑走同一道寻址门：`--lines` 与实跑共用同一证书校验、预估重跑面一致；`--mutation` 的预估同样不查差分，恒按强制重跑计数。
- **生产范围门不是插桩耐受问题**：`measure risk` 的测量宇宙是范围规则判定的生产 `.gd`。项目的 Gherkin 验收适配层（`addons/gqt_gherkin/` 下的 harness、validator 等）是验收规格与测试适配代码，不是生产代码，不进生产 CRAP；传入即被范围预检拒绝（契约见 [contract.md](contract.md) §13.9）。`--intolerant-tests` 处理的是测试身份的插桩失败门控与覆盖盲点披露，不是源文件范围排除，不能用来绕过这道门。原则同 §12「不可定位的变更具名失败，不猜失效面」：目标选错了就让调用方改目标，不给工具加绕路。
