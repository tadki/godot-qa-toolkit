# CI 缓存矩阵与测试归属判据

本文回答两个问题：一个测试怎么确定自己属于哪一个库；怎么保证测试在 CI 的环境最大可用。依据是 Owner 的指令：「一个测试怎么确定自己属于哪一个库，怎么保证测试在 ci 的环境最大可用」。本文是 qa-toolkit 库的落档版，同时承载三库矩阵总表；各库在各自 docs/ 留同口径落档版（godot-mcp：`docs/`，KOL：`.dev/docs/`）。

## 1. 三库 CI 缓存矩阵

| 库 | workflow（现有清单） | 触发 | 缓存需求 | 已落地 | Godot 依赖 |
|---|---|---|---|---|---|
| **godot-mcp**（fork tadki/godot-mcp） | `ci.yml`（server build+test+protocol）、`launch-ci.yml`（fast tier，61 行清单 = 60 个 `test_*` 入口 + 1 个 `selftest_` helper；shell 47 + node 14）、`launch-special.yml`（long/env/drift 三桶，dispatch+周 cron）、`release.yml`、`docs-live.yml`、`claude.yml` | push/PR main；special 手动+cron | **npm**（setup-node cache，server/package-lock）✅ 已落地；**Godot 二进制**：`launch-ci.yml` 与 `launch-special.yml` 已缓存（actions/cache@v4，key `godot-<os>-4.6.2-stable`），安装段是下载后直接解压、不校验；要对齐带校验的形态，按 `godot-binary-cache-design.md`「方案」一节换模板，并把校验安装脚本一并带过去 | npm ✅ / Godot ✅（未带校验） | headless 可用（t1_import 类）；GUI 实机层留 dev box |
| **KOL**（KingOfLikes-Godot） | `ci-gut-tests.yml`（GUT unit 硬闸口）、`ci-lint.yml`（Phase A advisory）、`pr-cleanup.yml` | master 分支的 push 与 PR；gut-tests 另有手动 dispatch | **Godot 二进制** ✅ 已落地（actions/cache@v4，key `godot-<os>-4.6.2-stable`，cache-hit 跳过下载 + `godot --version` fail-fast）；pip（gdtoolkit，ci-lint）未缓存（advisory 低频，暂缓）；`.godot/` 导入缓存可选进阶（见 `godot-binary-cache-design.md`「免费额度评估」一节，首期不启用） | Godot ✅ | headless GUT 必须；实机测留 dev box（§5.1） |
| **qa-toolkit**（本库） | `ci-pytest.yml`（3 条必需检查，跑快车道；用例条数不写死在这里，以 `docs/testing.md` 的三向收集为准）、`ci-realmachine.yml`（真机 CI 门：运行态门 standalone 8 片加聚合，不拦截 PR） | ci-pytest：`pull_request` / `workflow_dispatch`（无 `push`）；真机 CI 门：每天两次定时（UTC 04:00 与 12:00）+ 手动 | **pip**（gdtoolkit wheel）✅；真机 CI 门另有 **Godot 二进制**（actions/cache@v4，key `godot-<os>-<version>-stable-<sha512>`，版本与校验值都在 key 里；缓存未命中时下载官方 zip，经 `tests/ci/install_godot.sh` 先校验 sha512 再安装，按 `godot-binary-cache-design.md`「方案」一节）✅ | pip ✅ / Godot ✅（真机 CI 门） | 必需检查零 Godot 依赖；真机 CI 门装 Godot 并检出 KOL 取 `addons/gut` |

qa-toolkit 的三条 required checks 与 master ruleset `25349180` 的 contexts 逐字一致：

- `Fast pytest (unit + BDD, Python 3.10)`
- `Fast pytest (unit + BDD, Python 3.11)`
- `Fast pytest (unit + BDD, Python 3.12)`

两个 GQT workflow 的所有 KOL checkout 均使用 canonical slug
`Popkit-Games/KingOfLikes-Godot`；`ci-realmachine.yml` 不在 required checks 内。

免费额度结论：三库全部 ubuntu runner（Linux 1× 计价），公共仓库无额度限制 / 私有仓库 2000 分钟月额度内余量充足；缓存收益为纯减时。

## 2. 测试归属判据：「一个测试怎么确定自己属于哪一个库」

判据**按被测对象的归属域**（测试消费的资产/依赖），不按测试语言或目录名：

| 判定问题 | 归属 | 例 |
|---|---|---|
| 测试消费 fork 内核/控制面资产（launch/、server/、addon 协议行为、lease/端口/proxy）？ | **godot-mcp**（fork `launch/tests/`） | test_see1148_port_arbiter、test_see1273_t2_chain（shim replay） |
| 测试消费游戏系统资产（autoload/、systems/、scenes/、tests/<module> GUT 测试）？ | **KOL**（`tests/<module>` 或 `.dev/tests/` 消费方集成） | GUT unit、see1220 消费方集成 |
| 测试消费 qa-toolkit 自身工具行为（parser/gate/mutation/coverage 逻辑）？ | **qa-toolkit**（`tests/unit/`） | test_parser、test_mutation |

细化规则（与 `.dev/docs/devtests.md` 的边界裁定一致）：

1. **两棵测试树边界**（KOL 内）：被测对象是仓库级工具链（multica CLI/hooks/autopilot）→ `.dev/tests/`；被测对象是 godot-mcp fork 资产 → fork `launch/tests/`。
2. **qa-toolkit 的 GUT 依赖是「消费被测项目的 GUT」，不是「自带 GUT 资产」**：mutation/coverage 跑的是 `--project-root` 指向项目的 `addons/gut/`，工具自身资产为零 Godot 文件——所以其单测（mock GUT）归 qa-toolkit，而**真实跑 GUT 的端到端验证**归被测项目所在库的 CI（KOL ci-gut-tests 已覆盖）。
3. **新测试落位流程**：先答「被测资产在哪个库」→ 该库测试树；跨界（如 qa-toolkit 真实 GUT 冒烟）默认归被测项目侧，工具侧只留 mock 单测，避免同资产双树漂移。
4. **归属即维护权**：测试红时修测试的库就是资产所在库；drift 名单（godot-mcp launch-special drift bucket）由该库收敛。

## 3. 「怎么保证测试在 CI 环境最大可用」——headless 可跑性分级

四级分类（godot-mcp launch-special 三桶先例，三库通用口径）：

| 级别 | 定义 | CI 处置 | 例 |
|---|---|---|---|
| **fast** | 干净 ubuntu-latest checkout 上 headless 必绿，≤分钟级 | push/PR 硬闸口 | qa-toolkit 快车道；godot-mcp fast tier（含自 drift 毕业的 ws4_status_doctor / t16_runtime_identity 两项）；KOL GUT unit |
| **long** | headless 必绿但 ≥2min | dispatch/周 cron，非闸口 | godot-mcp t14 reaper grace（~90s+ 真实时钟） |
| **env-bound** | 需要 WSL2 dev box 资产（Windows Godot、live editor、/mnt/d、真实 lease 冲突） | **CI 显式留档 skip**（documented skip），永久 dev box；禁止伪装成 CONDITIONAL PASS | godot-mcp env bucket（测试树口径 7 项，见 launch-special.yml env echo 行）；KOL 实机测（owner-order §5.1） |
| （drift） | 当前红、非环境问题 | 非 blocking evidence run，收敛后毕业进 fast | godot-mcp drift 名单 |

最大可用性的四条通用手段：

1. **headless 优先**：测试设计阶段就要求无显示服务可跑；确需 GUI 的按 env-bound 留档，不硬塞进 CI。
2. **环境前置显式化**：class cache 缺失类前置（KOL 的 `godot --headless --import`）写进 workflow 步骤而非依赖本地残留。
3. **缓存版本 key 化**：pip/Godot/npm 三类缓存的 key 都带版本与 lockfile hash（见 `godot-binary-cache-design.md`「方案」一节），避免「缓存命中但版本漂移」。
4. **环境受限显式留档**：跑不了的测试在 workflow 里以显式 SKIPPED 行列出（可 grep），保持非 CI 可执行面可见——不静默省略。

## 4. 核对基准

godot-mcp 行的 Godot 缓存状态与 KOL 行的缓存写法，在 2026-12-11 按 GitHub 上各库默认分支的 workflow 文件核对过（godot-mcp `main` 头 `7f674fe`，KOL `master` 头 `7aeb251`）：两边缓存 key 都是 `godot-<os>-4.6.2-stable`，不带校验值，安装段是下载后直接解压。qa-toolkit 行以本仓的 workflow 文件为准。

文档与 workflow 实际不一致时，以 workflow 为准并回改本文档。
