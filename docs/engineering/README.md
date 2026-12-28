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
| [testing-ci-gate.md](testing-ci-gate.md) | 真机 CI 门 `ci-realmachine`：作业、触发、装 Godot 与升版、红源通知、通路自检；Bazel 真机 CI 与 GUT 钉值 |
| [testing-eta-acceptance.md](testing-eta-acceptance.md) | ETA 准确率验收：冻结 calibration 快照、全新 hold-out、`score` 判据 |
| [testing-bazel.md](testing-bazel.md) | Bazel 快车道与真机车道：账本与新鲜度、依赖锁、KOL 输入与双车道、选测闭包、CI 阶段边界与常用命令 |

本目录另有一篇 [add-checker.md](add-checker.md)，讲怎么新增检查器，不属于测试分册。

## 两条车道

| 车道 | 怎么选 | 用例 | 引擎 | 进 CI |
|---|---|---|---|---|
| 快车道 | 默认，`pytest tests/`；Bazel 形态 `bazel test --test_tag_filters=-real_godot //...`（见 [testing-bazel.md](testing-bazel.md)） | 未标记 `real_godot` 的全部用例，含录制回放用例 | conftest 注入的 stub，不拉真引擎 | 原生 pytest 是必需检查；Bazel 试跑暂非必需 |
| 真机组 | 显式选 `real_godot`；Bazel 形态 `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4`；正式跑法经运行器 `isolation_runner standalone`（见 [testing-gate.md](testing-gate.md)） | 带 `real_godot` marker 的用例（`tests/real/` 17 个目标 + 原 10 个纯真机目标，共 27 目标 74 条），含重录比对 | 真实 Godot（引擎与 GUT 由 `bazel/real_inputs.bzl` 固定） | 必需检查不跑；真机 CI 门每天两次定时；`ci-bazel` 的 `Real-Godot tests (affected)` 试跑非必需、仅本阶段非 Draft PR 与手动触发 |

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

2026-12-28 于 `6bfd5ba7` 实测：真机组经 `python3 -m pytest -m real_godot --collect-only -q`
收集 **74 条**、分布在 **27 个文件**（叠加 `addopts` 的 `-q` 后输出 27 行「文件: 条数」汇总，求和 74，
退出码 0；`MARKED_COUNT_PIN = 74`，见 [testing-lint.md](testing-lint.md) 的 S1）。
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

- `.github/workflows/ci-pytest.yml`（workflow 名 `ci-pytest`）的触发只有
  `pull_request` 与 `workflow_dispatch`，不配置 `push`；PR 合入只跑一遍快速门禁。
  `pull_request` 的 `types` 显式为 `[opened, synchronize, reopened, ready_for_review]`：
  draft PR 不跑检查（job 级 `if`），转 ready 时由 `ready_for_review` 触发。安装之后
  先过未定义名静态门，见 [testing-lint.md](testing-lint.md)。
  job ID 是 `pytest-unit`，只跑 Python 3.12 单档（job `timeout-minutes: 15`，
  Owner 2026-12-27 裁决），展开为以下一条 required check，且与 master
  ruleset `25349180` 的 required contexts 逐字一致：
  - `Fast pytest (unit + BDD, Python 3.12)`
- `.github/workflows/ci-realmachine.yml` 的触发是两条 `schedule`（UTC 04:00 / 12:00）
  与 `workflow_dispatch`，不在 required checks 内，也不拦截 PR；作业、触发细节、
  红源通知与通路自检见 [testing-ci-gate.md](testing-ci-gate.md)。
- Bazel 试跑工作流 `ci-bazel.yml`（job `Fast pytest (affected)` 与 `Real-Godot tests (affected)`）
  与 `ci-bazel-prewarm.yml` 不在 ruleset `25349180` 内、非必需检查，仅对 `shared/SEE-1820`
  的非 Draft PR 与手动触发生效，Draft PR 跳过其实际运行；必需检查未切到 Bazel，阶段 2 的
  27 个真机目标（`real_godot`、无 `manual`）已接入 Bazel 真机车道与预热。详见
  [testing-bazel.md](testing-bazel.md)「CI 阶段边界与试跑 workflow」与
  [testing-ci-gate.md](testing-ci-gate.md)「Bazel 真机车道与 GUT 钉值」。
- 两个 workflow 中所有 KOL checkout 的 `repository` 均为 canonical slug
  `Popkit-Games/KingOfLikes-Godot`；本地目录 `KingOfLikes-Godot`、secret 名
  `KOL_CHECKOUT_TOKEN`。
- 两条 workflow 都缓存 pip：`actions/cache@v4`，路径 `~/.cache/pip`，键是
  `pip-<runner.os>-py<Python 版本>-<pyproject.toml 的哈希>`。必需检查不依赖
  Godot：`ci-pytest.yml` 不装 Godot，mutation 与 coverage 的 GUT 路径在单测里全部
  mock。真机 CI 门另缓存 Godot 二进制，见 [testing-ci-gate.md](testing-ci-gate.md)。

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

# Bazel 真机车道（原生选测与缓存；验收强制真跑加 --nocache_test_results）
bazel test --test_tag_filters=real_godot //... --local_test_jobs=4 --test_output=summary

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
