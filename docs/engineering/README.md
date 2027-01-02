# 测试侧约定（入口）：两条车道、CI 触发与常用命令

本库自测（`tests/`）分两条车道：**快车道**不拉真引擎，默认命令只跑它；**真机组**
拉真实 Godot，必须显式选择。车道的实现是 `pyproject.toml`、`tests/conftest.py` 与
`tests/support/real_godot.py`。真机用例统一采用**只读模板 + 每条用例真拷贝**；三条
门槛用例是**录制回放**，归入快车道，录制件由真机上的重录比对背书。规则变了就同一
PR 改代码和对应分册，两者不一致时以代码为准。

本文是入口，讲车道归属、本库的测试放哪、CI 触发与常用命令；专题内容在以下测试分册里：

| 分册 | 讲什么 |
|---|---|
| [testing-lint.md](testing-lint.md) | 静态 lint 门（S1–S8、L1–L10、E1–E4 与 D1–D5）、18 条用例上限与基线、未定义名静态门（F821）、Bazel 门目标与新增真机用例写法 |
| [testing-replay.md](testing-replay.md) | 录制回放、重录比对、受录制件冻结约束的项 |
| [testing-gate.md](testing-gate.md) | 运行态门 `standalone`：本机一条命令、分片、聚合、耗时表；Bazel 真机车道与真机影响因素盘点表 |
| [testing-ci-gate.md](testing-ci-gate.md) | 真机 CI 巡检 `ci-realmachine`（作业、触发、装 Godot 与升版、红源通知）与 Bazel 门禁 CI（缓存模板、预热、git 鉴权、ruleset 切换与回滚） |
| [testing-eta-acceptance.md](testing-eta-acceptance.md) | ETA 准确率验收：冻结 calibration 快照、全新 hold-out、`score` 判据 |
| [testing-bazel.md](testing-bazel.md) | Bazel 快车道与真机车道：账本与新鲜度、依赖锁、KOL 输入与双车道、选测闭包、CI 门禁与缓存、常用命令 |

本目录另有一篇 [add-checker.md](add-checker.md)，讲怎么新增检查器，不属于测试分册。

## 两条车道

| 车道 | 怎么选 | 用例 | 引擎 | 进 CI |
|---|---|---|---|---|
| 快车道 | 默认，`pytest tests/`；Bazel 形态 `bazel test --test_tag_filters=-real_godot //...`（见 [testing-bazel.md](testing-bazel.md)） | 未标记 `real_godot` 的全部用例，含录制回放用例 | conftest 注入的 stub，不拉真引擎 | Bazel 选测目标必需检查 `Fast pytest (affected)`（非 Draft PR，Draft 跳过、转 ready 触发）；原生全量对照 `native-fast-pytest`（每天一次北京时间 12:00 定时，非必需） |
| 真机组 | 显式选 `real_godot`；Bazel 形态 `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4`；正式跑法经运行器 `isolation_runner standalone`（见 [testing-gate.md](testing-gate.md)） | 带 `real_godot` marker 的用例（`tests/real/` 17 个目标 + 其余 11 个真机目标，共 28 目标 75 条），含重录比对 | 真实 Godot（引擎与 GUT 由 `bazel/real_inputs.bzl` 固定） | Bazel 选测目标必需检查 `Real-Godot tests (affected)`（非 Draft PR）；原生全量运行器 `ci-realmachine` 每天一次北京时间 12:00 定时（非必需） |

- **默认只跑快车道。** 未传 `-m` 时选择式是 `not real_godot`；命令行传了 `-m`
  就以传入的为准。两组不相交，并集是全部用例。
- **真机组的正式跑法是经运行器逐条独立进程跑，以聚合为准**（Owner 2026-12-05
  裁决）。`pytest tests/ -m real_godot` 与 Bazel 真机车道（显式 `-m real_godot`，
  标签 `real_godot` 去掉 `fast`/`manual`，默认沙箱、`timeout="long"`；每个目标文件
  一个 pytest 进程，区别于运行器的每用例一个独立进程）是开发/选测
  入口，不作正式验收依据。真机影响因素盘点见 [testing-gate.md](testing-gate.md)
  「真机影响因素盘点表」，回放契约见 [testing-replay.md](testing-replay.md)。
- **归属看用例自己拉不拉引擎。** 录制回放用例回放的是真引擎的产物，自身零引擎，
  所以在快车道；给录制件背书的重录比对要在真机上重走场景，所以在真机组。
- **未标记用例强制走 stub。** conftest 的 autouse fixture 把 `GQT_GODOT_BIN` 钉到
  一个假二进制（`--version` 输出 `4.6.2-stable.official.stub`）。机器上装没装
  Godot，快车道结果都相同；需要真引擎的用例必须标 marker，否则拿到的是 stub。
- **marker 严格。** `addopts` 带 `--strict-markers`：未注册的 marker 让收集直接
  报错，不是告警。新 marker 先在 `tests/conftest.py` 的 `pytest_configure` 里登记。
- **真机组没有引擎是失败，不是 skip。** 用例经 `require_real_godot()` 取引擎，
  机器上没有真引擎时具名失败（`real godot binary unavailable`）。`tests/` 里不许
  写「引擎不可用就 skip」，也不许自带探测。
- **真机组的前置。** 原生跑法需机器装有 Godot（`GQT_GODOT_BIN`，或 `PATH` 上的 `godot`）
  且找得到 GUT addon（`GQT_FORMS_GUT_DIR` → `GQT_FORMS_GUT_CMDLN` 父目录 → 默认
  `~/tools/KingOfLikes-Godot/addons/gut`，以目录下有 `gut_cmdln.gd` 为准）。
  Bazel 真机目标由目标 `env` 自动注入 `GQT_GODOT_BIN` 与 `GQT_FORMS_GUT_CMDLN`，
  不依赖宿主的 `PATH` 与家目录回退。

真机组现收集 **75 条**、分布在 **28 个文件**（2027-01-02 于 `1fd54cca` 核对：条数由 S1 用例在 Bazel 下
实收集对账钉值 `MARKED_COUNT_PIN = 75`，见 [testing-lint.md](testing-lint.md) 的 S1；文件数由
`_iter_marked_files()` 实测。原生 `python3 -m pytest -m real_godot --collect-only -q` 叠加 `addopts`
的 `-q` 后输出「文件: 条数」汇总，逐行求和应等于钉值）。
钉死的只有真机组条数；快车道与全量收集条数随宿主能否找到 KOL 树（`KOL_ROOT` 或 `SEE1288_REPO`、
本地快照 tar，或并排 `KingOfLikes-Godot` 目录）浮动，不写死总数，两组数字都以三向收集对账为准。

## 本库的测试放哪

一条测试属于哪个库，看**被测对象**归谁，不按测试语言或目录名。测的是 gqt 自身的
工具行为（parser、gate、mutation、coverage 的逻辑），就归本库，放 `tests/` 下对应
的树，例如 `tests/unit/test_parser.py` 与 `tests/unit/test_mutation.py`。

- **gqt 消费被测项目的 GUT，自己不带 GUT 资产。** 各入口跑的是 `--project-root`
  指向的项目里的 `addons/gut/`，`src/` 下没有 Godot 文件。本库的用例需要 GUT 时，
  自带 mock，或者按真机组的前置从被测项目的检出里取 `addons/gut`。被测项目自己的
  测试归那个项目，不放本库，避免同一份资产在两棵测试树里各自漂移。
- **归属即维护权。** 测试红了，由被测资产所在的库修。

## CI 触发与必需检查

- `.github/workflows/ci-bazel.yml`（workflow 名 `ci-bazel`）是 Bazel 选测门禁：
  `pull_request`（`branches: [master]`，`types` 显式四值 `[opened, synchronize,
  reopened, ready_for_review]`）与 `workflow_dispatch`，不配置 `push`；Draft PR 跳过
  job，转 ready 由 `ready_for_review` 触发。**本 PR 换门目标必需检查**为下面两个 job
  显示名，**ruleset `25349180` 于 Owner 终批后合并前同步切换**（切换前线上 ruleset 的
  必需检查仍是旧名 `Fast pytest (unit + BDD, Python 3.12)`；取舍见
  [ADR-0032](../adr/0032-bazel-ledger-selection-and-two-tier-ci.md)）：
  - `Fast pytest (affected)`（job `affected-fast-pytest`，快车道选测）
  - `Real-Godot tests (affected)`（job `affected-real-godot`，真机目标选测（按派生真机名单））
- `.github/workflows/ci-bazel-prewarm.yml` 只由 `schedule`（`17 3 * * *` UTC）与
  `workflow_dispatch` 触发（无 `pull_request`），预热 master 作用域的三窄缓存供 PR
  经 `restore-keys` 公共前缀读取；旧原生检查 `ci-pytest.yml` 在本 PR 换门中退役删除。
- `.github/workflows/ci-realmachine.yml` 的触发是一条 `schedule`（UTC `0 4 * * *`，
  即每天一次北京时间 12:00；Owner 2026-12-29 指令 `01a2c05a` 与《大计划》v1.4 定）与
  `workflow_dispatch`，不在 ruleset `25349180` 内，也不拦截 PR：原生 `standalone`
  运行器跑每天一次全量真机（`standalone-aggregate` 带 `always()`），原生对照 `native-fast-pytest` 跑全量
  快车道原生 pytest、三道静态门原生命令并上传两份合并报告兜底账本漏记（触发器细节、
  红源通知与通路自检见 [testing-ci-gate.md](testing-ci-gate.md)）。门禁与缓存细节见
  [testing-bazel.md](testing-bazel.md)「CI 阶段边界与门禁切换」与
  [testing-ci-gate.md](testing-ci-gate.md)「Bazel 真机车道与 GUT 钉值」。
- 仓内所有 `actions/checkout` 的 KOL 检出 `repository` 均为 canonical slug
  `Popkit-Games/KingOfLikes-Godot`，本地目录 `KingOfLikes-Godot`、secret 名
  `KOL_CHECKOUT_TOKEN`（仅 `ci-realmachine.yml` 用 `actions/checkout` 检出 KOL）；
  `ci-bazel.yml` 与预热的 KOL tar 步骤在 `/tmp/kol`、`/tmp/godot-mcp` 用同一 canonical
  URL 加 `KOL_CHECKOUT_TOKEN` 拉钉值 SHA 现场制 tar。
- `ci-bazel.yml` 两 job 与 `ci-bazel-prewarm.yml` 零 pip，只缓存 Bazel 本体、依赖下载
  缓存与磁盘缓存三条窄路径（repos/disk 的 key 含 `${{ github.job }}` 隔离并带两行公共
  前缀 `restore-keys`）；`ci-realmachine.yml` 原生作业缓存 pip（`native-fast-pytest`
  键为 `pip-<os>-py3.12-<pyproject.toml 哈希>`），装 Godot 的三个作业另缓存 Godot 二进制。`Fast pytest (affected)`
  不拉真引擎（conftest stub，GUT 路径在单测里 mock）；`Real-Godot tests (affected)` 的
  引擎与 GUT 由 Bazel 仓库规则 `@godot_engine` / `@gut` 提供，不经 pip 或系统安装。
  真机 CI 门的 Godot 缓存见 [testing-ci-gate.md](testing-ci-gate.md)。

## 常用命令

以下命令都在仓库根目录执行，`PYTHONPATH="$PWD/src"` 保证测的是当前这棵树。
`addopts` 已带 `-q`，命令行再传 `-q` 会叠成 `-qq`，末尾的统计行就没了。
Bazel 快车道的日常、选测查询与新鲜度/门命令见 [testing-bazel.md](testing-bazel.md)「常用命令」。

```bash
# 快车道（默认）：不需要 Godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/

# 真机组：开发者顺手的跑法，不作验收依据。正式跑法见 testing-gate.md。
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_see1606_p2r1_d2_battery.py -m real_godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot

# Bazel 日常与门禁选测（在受管 worktree / 隔离副本跑，主检出里不跑 Bazel）
bazel test --test_tag_filters=-real_godot //...
bazel test //...
bazel test --test_tag_filters=real_godot //... --local_test_jobs=4

# 静态 lint 门全家族单独跑：S1–S8、L1–L10、E1–E4、D1–D5（规则实现在 tests/unit/lint_rules_*.py）
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_atomization_lint_see1658.py \
  tests/unit/test_atomization_lint_rev15_see1658.py \
  tests/unit/test_atomization_lint_s8_see1704.py \
  tests/unit/test_atomization_lint_see1771.py \
  tests/unit/test_atomization_lint_see1772.py \
  tests/unit/test_atomization_lint_forms_see1772.py \
  tests/unit/test_atomization_lint_see1773.py \
  tests/unit/test_atomization_lint_seam_see1773.py

# 未定义名静态门（CI 同一条命令）：通过时输出 All checks passed!
ruff check --select F821 .

# 录制回放三条，以及录制件的判红规则：快车道，不需要 Godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_c3r6_fakekill_see1631.py \
  -k "case_b or case_d or case_e"
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_c3r6_replay_rerecord_see1695.py \
  tests/unit/test_replay_seam_gates_see1695.py -m "not real_godot"

# 三向收集对账：前两行相加等于全部用例；第一行与第三行应相同
PYTHONPATH="$PWD/src" python3 -m pytest tests/ --collect-only -v | tail -1
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot --collect-only -v | tail -1
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m "not real_godot" --collect-only -v | tail -1

# 看没有引擎时的行为：预期全部 errors、退出码 1，报 real godot binary unavailable
GQT_GODOT_BIN=/nonexistent/godot PYTHONPATH="$PWD/src" \
  python3 -m pytest tests/unit/test_see1606_p2r1_d2_battery.py -m real_godot
```
