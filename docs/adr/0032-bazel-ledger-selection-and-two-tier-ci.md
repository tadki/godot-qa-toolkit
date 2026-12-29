# ADR-0032：账本选测与两层 CI

- **状态**：Accepted
- **日期**：2026-12-26（Owner 裁决，北京时间 09:58、10:18、10:54、14:45）
- **关联**：SEE-1816（《大计划》v1.3）、SEE-1821（阶段 3 换门），PR #147；取代 [ADR-0014](0014-real-machine-ci-gate-does-not-block-prs.md)；正式全量真机验收跑法仍守 [ADR-0011](0011-standalone-runner-is-the-official-real-godot-lane.md)；现状与命令见 [testing-bazel.md](../engineering/testing-bazel.md)、[testing-ci-gate.md](../engineering/testing-ci-gate.md)

## 背景

ADR-0014（Owner 2026-12-05 裁决）定「PR 合入只检查快车道，真机 CI 门不拦 PR」，前提是当时无法按真机覆盖面挑出受影响用例，全量真机每次都要全跑。原生 `ci-pytest.yml` 全量快车道与 `ci-realmachine.yml` 原每日两班真机分属两套入口，本地日常命令与门禁命令不同源。

Bazel 的文件级依赖账本（Gazelle 生成并随代码入库的 BUILD `deps`/`data`）加原生结果缓存改变了这个前提：真机的引擎（`@godot_engine`）与 GUT 子树（`@gut`）可固定钉值进 `data`/`env` 成为账本输入，漏选与漏跑都变成输入摘要失配问题。实测改 `cli_envelope.py` 一行注释只波及 27 个真机目标中的 11 个（`rdeps` 真子集），改 conftest 闭包内文件才会波及全部 27 个——按覆盖面选测在真机侧成立。需要解决的是两层怎么分工、私有 KOL 内容怎么不进公开仓缓存、账本漏记由谁兜底。

## 决策

Owner 裁决（2026-12-26）：gqt 自测采用 **Bazel 账本选测 + 两层 CI**，取代 ADR-0014 的「真机 CI 不拦 PR」定位；只用 Bazel 原生账本与结果缓存机制，不自写选测脚本或自定义 runner。

1. **合并门禁层**：`ci-bazel.yml` 设两条按内容命名的必需检查——`Fast pytest (affected)` 跑 `bazel test --test_tag_filters=-real_godot //...`，`Real-Godot tests (affected)` 跑 `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4`（CI 加 `--test_output=summary`）。两者对所有目标 `master` 的非 Draft PR 生效（`pull_request.types` 显式含 `ready_for_review`），Draft 跳过省 runner 分钟数、转 ready 触发。真机按账本选测进合并门禁，取代「PR 只跑快车道」；`ci-realmachine.yml` 原生全量运行器本身仍不进必需检查。ruleset `25349180` 的 `required_status_checks` 由 `Fast pytest (unit + BDD, Python 3.12)` 换成这两条新名，于 Owner 终批后合并前由 Owner 或获明确授权的 Atlas 切换。
2. **本地与门禁同为 Bazel 选测**：日常快车道 `bazel test --test_tag_filters=-real_godot //...`，本地全量 `bazel test //...`，按依赖图与原生缓存跳过未受影响且已绿的目标；不设 `--keep_going`、不默认加 `--nocache_test_results`，缓存取不到就老实全跑。原生 `pytest` 保留为对照跑法。门禁与预热的 Python 依赖由 Bazel hermetic 3.12 工具链和锁内 hub 提供，零 pip，Bazel 8.9.0 官方直链下载并核 sha256。
3. **巡检层兜底**：`ci-realmachine.yml` 每天一次（UTC `0 4 * * *`，名义北京时间 12:00）加手动触发（Owner 2026-12-29 指令 `01a2c05a` 与《大计划》v1.4 修订；原每日两班（2026-12-29 起改为每天一次））。原生 `standalone` 运行器照旧全量真机、8 分片加聚合（`standalone-aggregate` 的 `if` 带 `always()`，分片失败仍聚合并判红），正式真机验收仍以每用例一进程的运行器聚合结果为准（ADR-0011）。新增原生对照 job `native-fast-pytest`（`Native full pytest (control)`）：不经 Bazel，跑全量快车道原生 pytest、F821 / Import / Complexity 三道原生命令，产出并上传两份合并报告 `bdd-step-resolution.json` 与 `pytest-run.json`（这两份报告只在它这里产出）；它兜的是 Bazel 账本漏记，与被兜底路径不同源。`notify-red.needs` 纳入 `native-fast-pytest`。
4. **三道静态门目标化**：F821（`//:ruff_f821_test`）、Import（`//:import_gate_test`）、Complexity（`//:complexity_gate_test`）做成 Bazel 测试目标挂在快车道依赖图内随选测运行（F821 在 Bazel 侧扫 `src` 与 `tests`）；原生命令保留在 `native-fast-pytest` 作对照。旧 `ci-pytest.yml`（含旧必需检查 job `Fast pytest (unit + BDD, Python 3.12)`）退役删除。
5. **三窄缓存、按 job 隔离 key 与独立预热**：`actions/cache@v4` 只缓存三条窄路径——Bazel 本体 `~/.cache/bazel-bin/8.9.0`、依赖下载缓存 `~/.cache/bazel/*/cache/repos`、磁盘缓存 `~/.cache/bazel-disk-cache`，绝不缓存整个 `~/.cache/bazel`（`execroot` / `bazel-out` / 测试 `_tmp` 含 KOL 解包内容）。repos 与 disk 的 `key` 含 `${{ github.job }}` 隔离两车道，`restore-keys` 两行依次为本 job 车道前缀与去掉 `${{ github.job }}` 的公共前缀，兼顾车道隔离命中与跨车道/预热回退；bin 用固定版本+摘要短码 key。独立 `ci-bazel-prewarm.yml` 只由 `schedule`（`17 3 * * *`）与 `workflow_dispatch` 触发（无 `pull_request`），全量预热快慢两车道写 master 作用域缓存，PR 经公共 `restore-keys` 前缀只读命中。
6. **KOL 私有内容防泄露与取树鉴权**：4 个直接消费 KOL 私有树的 `KOL_TARGET_LABELS` 目标带 `local`、`no-cache`、`no-remote-exec` 三标签，KOL 私有 tar 放在 `third_party/` 工作区文件输入而不走 `http_archive`，避免 KOL 私有内容写进会被上传到公开仓 GitHub 缓存的 disk/repo cache；真机目标只用公开插件 GUT 子树与官方引擎，不带 `no-cache`。CI 制 KOL tar 用 `/tmp/kol` 与 `/tmp/godot-mcp` 临时仓局部 `git -C ... config` 写入 `insteadOf`（不写全局配置）、不带 `--filter=` 地 `fetch --depth=1` 显式拉三个钉值 SHA 后 `git archive` / 制树脚本打包，任一步失败具名 fail-fast（无 `|| true` / `|| echo`、无 token 空时静默跳过）。Bazel 拉私有 `@gut` 的凭据由 `Bazel test` 前的 `Configure git auth for Bazel repository fetch` 步骤写入 runner 一次性 `$HOME/.gitconfig`（`chmod 600`）提供，不进入缓存 path、测试 `env` 或 runfiles。
7. **JUnit 证据**：两 Bazel job 以 `if: always()` 从 `"$(bazel info bazel-testlogs)"` 收集 `test.xml` 并上传 `bazel-junit-${{ github.job }}`（仓根无 `bazel-testlogs` 链接，须用 `bazel info` 取路径）。

## 备选方案与否决理由

- **维持 ADR-0014「真机 CI 不拦 PR、PR 只跑快车道」**：否决（Owner 裁决，2026-12-26 09:58、10:18）。当时不拦的理由是全量真机太慢且无法甄别影响面；账本选测后受影响真机可在 PR 内针对性重跑，继续把真机排除在合并门禁外会让真机覆盖回归带窗合入。`ci-realmachine` 原生全量巡检仍不拦 PR，两层各守其位。
- **自写选测脚本、按测试函数插桩覆盖图选测或按业务域凑约 40 个测试组**：否决（Owner 裁决，2026-12-26 10:54、14:45「只用 Bazel 原生机制」）。覆盖图易过期且抓不到配置与数据输入变化；一个测试脚本文件一个 `py_test` 目标粒度清晰、与原生进程模型和缓存单位一致。
- **用自定义 `bazel run` 编排器或审计守卫替代原生 `bazel test` 门禁**：否决。原生 `bazel test` 已按 action key 与结果缓存决定执行/跳过，额外桥接层增加自维护机制与误判面。
- **关闭 Nx / Turborepo（D-63 / 跨仓编排旧提议）**：关闭，不引入（Owner 2026-12-26 09:58 认同关闭）。① gqt 自测的文件级选测与结果缓存归 Bazel 原生依赖图与缓存，Nx / Turborepo 面向任务/包级编排，读不懂 Python 文件间调用粒度，粗粒度分筐会把整筐测试重跑，叠加第二层缓存反而与 Bazel 缓存职责重叠；② 跨仓「重度耦合构建链」前提不成立——gqt 是独立的 Python 工具仓，游戏仓 CI 直接安装消费 gqt，几仓之间没有需要统一总调度联动编译的硬构建依赖；③ 本轮范围锁定在 gqt 自身测试层，不做跨仓编排（`pending-decisions.md` 无 Nx / Turborepo 未决项）。以后真出现跨仓联动需求再单独立项评估。
- **预热 workflow 随 PR 触发或为门禁开启 `--nocache_test_results`**：否决。PR 触发预热会写 PR 作用域缓存并与门禁争缓存 key；门禁关掉结果缓存就退化成每次全量，违背账本选测初衷。缺预热缓存时由 `restore-keys` 回退，仍 miss 则全量真跑。

## 后果与代价

- **收益**：本地日常与合并门禁同为 Bazel 选测；真机覆盖面回归在 PR 阶段按账本拦截而不必每次全跑真机；原生每天一次全量运行器 + 同源外原生对照把「账本漏记」与「缓存假命中」交给不同源路径兜底；KOL 私有树与凭据均有明确隔离边界。
- **代价与约束**：
  - ruleset `25349180` 属于外部状态，代码合入与 ruleset 切换必须成对完成（先切 ruleset 再转 ready 实跑两检查全绿后合并，或用留档 JSON 回滚时同步恢复旧检查名）；Draft PR 跳过检查意味着看合并绿必须看非 Draft 运行结果。完整回滚除 `git revert -m 1` 合并提交恢复 `ci-pytest.yml` 外，还须同步恢复 ruleset 旧 `required_status_checks`（详见 [testing-ci-gate.md](../engineering/testing-ci-gate.md)）。
  - `tests/` 目标普遍直挂 `//tests:conftest`，其传递闭包含根公共 `conftest` 的全部 `src` 依赖；经 2026-12-29 CF1 修复（PR #157），闭包内 `src` `py_library` 已从 59 个收窄为 **2** 个（`gutexec`、`digest`），改 `map_errors.py` 命中的 `py_test` `rdeps` 从 548 个降为 **66** 个（真机 2/27），并由 `tests/unit/test_conftest_dependency_lint.py` 静态 lint 防回归（根 `conftest` 静态 `src` 闭包文件数上限 10、实测 8），详见 [testing-bazel.md](../engineering/testing-bazel.md)。
  - Bazel 真机目标是每目标文件一个 pytest 进程，不替代正式全量验收的每用例一进程 `standalone` 运行器；`native-fast-pytest` 与 `ci-realmachine` 依赖私有仓 `KOL_CHECKOUT_TOKEN` 与 Godot 下载外部条件，其定时运行不在 PR ruleset 内。
