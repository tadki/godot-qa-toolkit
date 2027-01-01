# 测试侧约定：运行态门 standalone

本文讲真机组的正式跑法：运行器逐条独立进程冷跑、本机一条命令分片并行、聚合退出
门、显式失败与耗时表。车道归属见 [README.md](README.md)；在 CI 上跑同一套门的
真机 CI 门见 [testing-ci-gate.md](testing-ci-gate.md)。

## 运行态门：standalone

入口是 `tests/ci/isolation_runner.py`，只有 `standalone` 一个模式（Owner 2026-12-05
裁决）：真机组的 75 条用例（运行时 `--collect-only` 实测条数，见下「真机条数实测」）**逐条独立进程冷跑一遍**，每条用例配全新的 HOME / XDG /
TMPDIR、一份引擎账和一份统一层拉起账。每条用例查五件事：

| 查什么 | 判据 |
|---|---|
| 通过且可归因 | 用例没有红、没有超时；进程退出码大于 0 而 JUnit 里没有红，记 `run_error`；用例必须出现在 JUnit 的执行面里 |
| 引擎账 | 大于 0。只有 `--version` 探测的用例具名披露（`version_only`），不算失败 |
| 模板与克隆 | 只读模板冻结后快照一致；克隆树与模板树没有同一 inode 的文件 |
| 环境与登记全局 | 用例前后的 `GQT_*` 环境键与登记的产品模块全局零差异（探针 `tests/ci/isolation_probe.py`；探针账本缺会话起点、或观察到的用例数与 JUnit 对不上，同样记 `run_error`） |
| 账本对账（G6） | 引擎账里的每一条都对得上统一层的拉起记录（发起进程号与 argv 相同，同一对发起进程号加 argv 多次拉起按计数对账），统一层也没有多余的记录；拉起失败的尝试豁免。对不上的条目具名进分片记录（`g6_violations`，带 argv、进程号、发起模块） |

**真机条数实测。** 在交付头仓库根执行下列命令，退出码 **0**：

```bash
python3 -m pytest -m real_godot --collect-only -q
```

输出摘要（`pyproject.toml` 的 `addopts` 已带 `-q`，叠加 `-q` 后输出「文件: 条数」汇总而非逐 nodeid）：计数区共 **28 行**（首行 `tests/bdd/test_see1550_forms.py: 9`，末行 `tests/real/...` 或 `tests/unit/...` 各真实文件一行），各行条数求和 = **75 条**（当前运行时收集条数：11 个非 `tests/real/` 真机目标 34 条 + `tests/real/` 17 个目标 41 条），文件数 = **28 个**；后附的 warnings 区不改变收集条数与退出码。同一收集口径由 S1 守卫 `tests/unit/test_atomization_lint_see1658.py` 的 `MARKED_COUNT_PIN = 75` 钉死。按 Owner 口径，`pytest -m real_godot` 只是开发者便捷跑法，正式验收以本节 `standalone` 聚合为准；Bazel 真机车道（见本文末「Bazel 真机车道」）是同一批用例的第二条原生入口。

**挂载位置：有真实 Godot 与 GUT addon 的宿主上，于 QA 最终头执行；CI 里由真机 CI 门
跑同一套（每天一次：北京时间 12:00、UTC `0 4 * * *`，加手动 `workflow_dispatch`，不随 PR/push 触发，且非合并闸口必需检查；依 Owner 2026-12-29 指令 `01a2c05a` 与《大计划》v1.4，详情见 [testing-ci-gate.md](testing-ci-gate.md)）。** 运行器每次从 `--project-root` 按内容供给一个无 `.git`、
无硬链接的 `--run-root` 真副本，用例都在副本里跑，不在交付树里跑。`--run-root`
必须位于 `/tmp` 下，且与项目根互不包含；不要把它指向交付树或任一项目目录的祖先。
命令在仓库根目录执行，用模块形式调用（与 CI 相同，不需要另设 `PYTHONPATH`）。
调用前显式设置引擎和 GUT 来源：

```bash
export GQT_GODOT_BIN=/path/to/godot
export GQT_FORMS_GUT_DIR=/path/to/KingOfLikes-Godot/addons/gut
# HOME 被隔离时保住用户级的 site-packages（pytest 装在那里）；平时是空操作。
export PYTHONUSERBASE="${PYTHONUSERBASE:-$HOME/.local}"

# 每轮用一个新的工作目录。聚合读的是输出目录里同前缀的全部分片文件，
# 留着上一轮的分片会把结果凑错。
test ! -e /tmp/realmachine-gate && mkdir /tmp/realmachine-gate

# 预检：引擎与 GUT 来源齐备才继续（CI 分片作业的第一步）。
sh tests/ci/ci_preflight.sh "$GQT_GODOT_BIN" "$GQT_FORMS_GUT_DIR"
```

**本机一条命令，分片并行。** 不带片号参数时，运行器按耗时表把 75 条真机收集用例分片（表里没有的用例按缺省权重入片，见下「耗时表」），在本机并行
起多个进程各跑一片（每片一份新的 run 副本），跑完自动聚合。分片文件、聚合与退出门
和 CI 用的是同一段代码：

```bash
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/run \
  --plan-file tests/ci/standalone-durations.json \
  --out /tmp/realmachine-gate/out/standalone.json
```

- 开头一行 `parallel: 8 shards, jobs=<并发数>` 给出分片数与并发数：`--shards` 缺省
  8；并发数 `--jobs` 缺省取 `min(分片数, CPU 核数)`（16 核机器上是 8），要指定就
  给一个正整数。
- 输出目录事先不存在会自动建，但建目录发生在跑完、写分片文件的时候；本轮产物是
  8 个分片文件 `standalone.json.sa-<片号>.json` 和聚合文件 `standalone.json`。
- 退出码只由聚合决定。分片的非零退出码只在 stderr 里列成一行
  `shard rc != 0: [...]`。分片数不要多于用例数：多出的片是空片，具名拒绝
  （`EMPTY-SLICE`），但这一片的非零退出码不改变整条命令的结果。
- 耗时因机器与负载而异。在一台 16 核机器上按缺省并发实测，一遍在 249 到 312 秒
  之间（三次）；CI 上最终头一轮 8 片的用例墙钟相加是 1130 秒
  （[run 47550810011](https://github.com/tadki/godot-qa-toolkit/actions/runs/47550810011)，
  代码头 `65e822e`）。

**带片号：只跑一片（CI 矩阵的用法）。** 带 `--shard-id` 时只跑一片，CI 的分片矩阵
就是每个片号起一个作业；本机要单独复现某一片时同此。片号从 0 起，结果写进
`<out>.sa-<片号>.json`，退出码只反映这一片：

```bash
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/sa-3 \
  --plan-file tests/ci/standalone-durations.json \
  --shards 8 --shard-id 3 \
  --out /tmp/realmachine-gate/out/standalone.json
```

八片齐了之后聚合；验收以这一步的退出码和判定行为准：

```bash
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/agg \
  --out /tmp/realmachine-gate/out/standalone.json --aggregate
```

聚合不拉引擎，但要收集一遍用例面来对账：输出目录里同前缀的分片文件必须让每条用例
恰好出现一次，缺片、重复都具名拒绝（退出码 2）。聚合不核对分片文件是不是同一轮
产生的，所以每轮用新的输出目录。

**看结论。** 聚合绿时打印一行判定，退出码 0（下行为判定行形态示例，`nodeids` 等于当前收集面 75，`version_only` 等披露计数按实际运行填写）：

```text
nodeids=75, failed=0, timeout=0, run_error=0, engine_ledger_zero=0, not_collected=0, version_only=1, g5=0, g4=0, g6=0
```

`failed`、`timeout`、`run_error`、`engine_ledger_zero`、`not_collected`、`g5`、`g4`、`g6`
八项全为 0 才算门绿，任一非 0 退出码为 1。`version_only` 是披露计数，不是失败项：
引擎账只有 `--version` 的用例逐条列在 stderr 的 `VERSION_ONLY:` 行里。

**分片的退出码不含 g5 与 g4。** 分片只在出现红、超时、`run_error`、未收集、引擎账
为零或 G6 违规时返回非 0；G5 / G4 的违规照常写进分片 JSON，但只在聚合的退出门里判定。
分片全绿不等于门绿，验收以聚合的退出码和判定行为准。

**G6：账本对账。** 统一层是 `gutexec/engine.py` 的三个拉起原语
（`spawn_godot` / `run_godot` / `spawn_resident_worker`），每次拉起留一条带发起模块的
记录。开关是 `GQT_G6_LEDGER`，运行器逐用例注入，指向该用例的统一层账
`g6-unified-<用例>.jsonl`；开关不在时统一层不写任何账，引擎子进程的环境变量不变。
对账用两份账：引擎账（记账转发器每次引擎调用记一行，五列：时间戳、进程号、发起
进程号、cwd、参数串）与统一层账。负对照是在副本里加一条绕过统一层直拉引擎的标记
用例，跑一轮后聚合 `g6=1`、退出码 1，stderr 的 `G6_VIOLATION:` 行点名这条用例。对账
规则的正反两面钉在 `tests/unit/test_g6_reconciliation_see1705.py`。

**显式失败。** 缺前置、坏参数、聚合对不上都是具名拒绝，退出码 2，不静默绿；预检的
拒绝退出码 1。下面每条至多调一次引擎 `--version`，不跑任何用例：

```bash
# 缺引擎：运行器具名拒绝，退出码 2。
env -u GQT_GODOT_BIN python3 -m tests.ci.isolation_runner standalone \
  --project-root . --run-root /tmp/realmachine-gate/neg-engine \
  --out /tmp/realmachine-gate/neg-engine.json

# 缺 GUT 来源：预检具名拒绝，退出码 1。
sh tests/ci/ci_preflight.sh "$GQT_GODOT_BIN" /tmp/definitely-no-gut

# run 副本不在 /tmp 下：具名拒绝，退出码 2。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root "$PWD/neg-runroot" --shard-id 0 \
  --out /tmp/realmachine-gate/neg-runroot.json

# 片号越界：具名拒绝，退出码 2。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/neg-shard-id \
  --plan-file tests/ci/standalone-durations.json \
  --shards 8 --shard-id 8 \
  --out /tmp/realmachine-gate/neg-shard-id.json

# 分片数多于用例数：多出的空片具名拒绝，退出码 2。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/neg-empty-slice \
  --plan-file tests/ci/standalone-durations.json \
  --shards 64 --shard-id 63 \
  --out /tmp/realmachine-gate/neg-empty-slice.json

# 显式给的耗时表不存在：具名拒绝，退出码 2，不退回缺省权重。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/neg-plan \
  --plan-file tests/ci/no-such-durations.json \
  --shards 8 --shard-id 0 \
  --out /tmp/realmachine-gate/neg-plan.json

# 缺分片：聚合具名拒绝，退出码 2。输出目录里只放一片，就来试聚合。
mkdir /tmp/realmachine-gate/partial
cp /tmp/realmachine-gate/out/standalone.json.sa-0.json /tmp/realmachine-gate/partial/
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/agg-partial \
  --out /tmp/realmachine-gate/partial/standalone.json --aggregate
```

**清理。** 运行器不自动清理：每条用例的隔离目录和账本目录留在门目录根下的
`see1684-gate-*`，run 副本留在 `--run-root` 下，都由调用方在验收结束后删除。本机
一条命令跑一遍，实测留下 63 个目录和 184 MB 的 run 副本。

门目录根缺省是 `/tmp`，可以用环境变量 `GQT_GATE_TMP_ROOT` 指到别的目录，主要给
单测用：门单测把它指到 pytest 的 `tmp_path`，所以快车道跑完不往 `/tmp` 留目录。
真机跑法不要设它。根固定在 `/tmp` 是有意的：宿主会清自己的临时目录，根中途被删
会让探针和账本写入失败。

**耗时表。** `tests/ci/standalone-durations.json` 是「用例 nodeid → 墙钟秒」的表，
现值 **74 条**（2026-12-29 由 QA 首轮验收产出的 `standalone.json` 聚合工件生成）。它是真机 CI
实测产出的工件，只按下文「再生成」回填，不手工填数。当前真机收集面是 **75 条 / 28 个文件**
（11 个非 `tests/real/` 真机文件 34 条 + `tests/real/` 17 个文件 41 条）：表里缺
`tests/unit/test_see1836_s3_sentinel_real.py` 的 1 条，这一条分片时按 30 秒缺省权重入片，待真机 CI
重新产出后回填。分片按它做 LPT 均衡：
用例按耗时降序逐个放进当前累计耗时最小的一片，每条恰好落一片；耗时相同的按 nodeid
字典序定稳定序。按现表（74 键）对表内 nodeid 纯函数求和，8 片计划负载在 **340.2 到 347.2 秒**
之间，合计 **2738.4 秒**（2026-12-29 用 `tests.ci.isolation_contracts.duration_balanced_plan`
实测，未启动引擎；2027-01-02 于 `1fd54cca` 复算读数不变）。表内最大权重为 `test_double_hang_kills_with_registry`（154.4 秒）。

- 表里没有的用例按 30 秒的缺省权重入片，并在 stderr 具名列出（`PLAN: missing
  durations for N nodeid(s), using default 30s: [...]`），不致命；不带 `--plan-file`
  时全部用缺省权重。真机用例有增减时，用下一次全覆盖全绿的真机 CI 门运行产出的工件更新这张表（见下「再生成」）。
- 显式给了 `--plan-file` 而文件不存在、不是合法 JSON 或不是对象，一律具名拒绝
  （退出码 2），不静默退回缺省权重。
- 表里的值是某一次 CI 运行的实测，运行之间有波动。它只决定怎么分片，不参与判定；
  收集面之外的条目不参与分片。

再生成：取一次全覆盖全绿的真机 CI 门运行，从它的聚合工件里读每条用例的 `wall_s`。
本机聚合文件的形态相同，但分片均衡要匹配 CI runner 的耗时，所以用 CI 的工件：

```bash
gh run download <run-id> --repo tadki/godot-qa-toolkit \
  -n gate-sa-aggregate -D /tmp/realmachine-gate/durations
jq -j -S --indent 1 'reduce .nodeids[] as $r ({}; .[$r.nodeid] = $r.wall_s)' \
  /tmp/realmachine-gate/durations/standalone.json \
  > /tmp/realmachine-gate/durations/standalone-durations.json
diff <(jq -S 'keys[]' tests/ci/standalone-durations.json) \
     <(jq -S 'keys[]' /tmp/realmachine-gate/durations/standalone-durations.json)
cp /tmp/realmachine-gate/durations/standalone-durations.json \
  tests/ci/standalone-durations.json
jq length tests/ci/standalone-durations.json
```

`diff` 没有输出说明键集合没变；有输出说明真机组的收集面变了，逐条核对后同样覆盖。
最后一行的条数应与真机组运行时条数一致（当前收集 75 条；仓内现表 74 键，缺哨兵那条，回填后 `diff` 应为空）。

## Bazel 真机车道

真机用例在 Bazel 下由统一宏 `pytest_test` 按 `real_godot` 标签接入（见 [testing-bazel.md](testing-bazel.md)）：28 个真机目标（11 个 `tests/real/` 之外的目标 + 17 `tests/real/`）去掉 `fast`/`manual`、加 `real_godot`（不带 `no-cache`），`args` 前导 `["-p", "no:randomly", "-m", "real_godot"]`（`tests/conftest.py` 在未传 `-m` 时默认反选 `not real_godot`，漏传会收集 0 条假绿），默认沙箱执行、`timeout` 缺省 `"long"`。常用跑法：

```bash
# 真机车道全量（默认沙箱，命令行指定 --local_test_jobs=4）
bazel test --test_tag_filters=real_godot //... --local_test_jobs=4

# 验收强制真跑一次（绕过测试结果缓存）
bazel test --test_tag_filters=real_godot //... --nocache_test_results --test_output=summary --local_test_jobs=4

# 查本阶段真机目标与收集条数（-q -v 输出逐 nodeid；-q 两次只给「文件: 条数」汇总）
bazel query 'attr(tags, "real_godot", kind("py_test rule", //tests/...))' --output=label
python3 -m pytest tests/ -m real_godot --collect-only -q -v -p no:cacheprovider
```

引擎与 GUT 输入由 `bazel/real_inputs.bzl` 的官方仓库规则固定（引擎 `http_archive` 按 SHA512 转 SRI `integrity` 校验；GUT 从 KOL 固定提交稀疏检出 `addons/gut/`，升级只改 `bazel/real_inputs.bzl` 的 `GUT_KOL_COMMIT` 这一处常量，升级细节见 [testing-ci-gate.md](testing-ci-gate.md)「GUT 升级步骤」）。宏 `data`/`env`/`args` 与 conftest rootpath 绝对化接线见 [testing-bazel.md](testing-bazel.md)「常用命令」末段。真机目标不带 `no-cache`，按 Bazel 原生依赖图与结果缓存决定跑不跑：改被依赖的源文件只重跑受影响真机目标；换引擎或 GUT 版本使全部真机目标重跑。

进程模型与正式验收边界：**Bazel 真机目标是每个目标文件一个 pytest 进程**（28 个文件各起一个 pytest 进程跑文件内全部真机用例；单条引擎子进程的隔离 HOME 仍由 `engine_subprocess_env` 每次独立新建），而 `standalone` 运行器是**每条用例一个独立 pytest 进程**并逐条查引擎账、模板快照与 G5/G6 全局/统一层对账。因此 **正式全量真机验收仍是 `python3 -m tests.ci.isolation_runner standalone`**（见本文上节，每天一次北京时间 12:00 定时巡检同此），Bazel 真机车道和 `pytest -m real_godot` 是开发/选测入口。

## 真机影响因素盘点表

表头固定如下；「去向」逐项写明进了哪个 Bazel 账本输入，或为什么不进账本。

| 因素 | 来源位置 | 去向 | 依据 |
|---|---|---|---|
| 真 Godot 引擎二进制、版本号与校验值 | `.github/workflows/ci-realmachine.yml` 的 `GODOT_VERSION`/`GODOT_SHA512`；`bazel/real_inputs.bzl` 的 `http_archive(name="godot_engine")` | 进账本（`@godot_engine//:godot` 进真机 `data`；`env GQT_GODOT_BIN="$(rootpath @godot_engine//:godot)"` 经 conftest 绝对化；仓库规则 `integrity` 按同一 SHA512 转 SRI 校验） | 目标文件内容摘要进入 test action key：换版本或校验值全部真机目标重跑（§SPEC-B8① 实测 Godot 4.6.1 时 `(cached)=0`）；`bazel/real_inputs.bzl` 与 `ci-realmachine.yml` 的 SHA512 逐字一致（`check_pins_b3.py` 实测 `engine_sha512_match=1`） |
| GUT addon 源码子树 | KOL 仓固定提交的 `addons/gut/`；`bazel/real_inputs.bzl` 的 `GUT_KOL_COMMIT` 与 `git_repository(name="gut", sparse_checkout_patterns=["addons/gut/"], init_submodules=False)` | 进账本（`@gut//:gut` 进真机 `data`；`env GQT_FORMS_GUT_CMDLN="$(rootpath @gut//:gut_cmdln)"` 经 conftest 绝对化，`gut_addon_src()` 取父目录；文件内容摘要进 action key） | 稀疏检出只含 `addons/gut/`（无 `.git`、无 KOL 游戏文件），不设 `strip_prefix`；换 GUT 提交 `35d46f29…` 实测 `(cached)=0` 且 27/27 绿（§SPEC-B8②）；缺 `.gdignore` 的 `7d418124…` 因重复 `gut/**` 被引擎导入而 8 红（已弃用）；GUT 钉值 `grep -rnIF` 仓内计数=1 |
| Python 测试源码、`tests/conftest.py`、被测 `src/` 模块、`tests/support` helpers 与 fixtures、BDD `.feature`（被真机用例消费） | `tests/real/*.py`（17 个 `_real` 文件 + 其余 11 个真机测试文件）、`tests/conftest.py`、`src/godot_qa_toolkit/**`、`tests/support/**`、`tests/fixtures/see1550_forms`、`tests/unit/recordings/c3r6`、`features/*.feature` | 进账本（Gazelle 生成的 `srcs`/`deps` 闭包 + 宏 `data`；`//tests/fixtures:see1550_forms_tree` 与 `//tests/unit:recordings_tree` 按读取目标精确补挂；`//:gqt_features` 只给 BDD；`src_tests_py_tree` 含 `//tests/real:py_tree`） | Bazel 原生依赖图按文件内容摘要建 action key；改 `src/godot_qa_toolkit/cli_envelope.py` 一行注释实测只重跑 `rdeps` 命中的 11 个真机目标（§SPEC-B4 `act=11 exp=11 all=27`）；helper 移动后 E4a 聚合引用总量与 master 原版 diff=0 |
| `pyproject.toml` pytest 配置、`pytest`/`pytest-bazel`/`pytest-randomly`/`pytest-timeout` 等锁内依赖 | `pyproject.toml`、`requirements_lock.txt`、`@pypi` hub、`//:gqt_pyproject` | 进账本（宏 `data` 挂 `//:gqt_pyproject`；`deps` 挂 `@pypi//pytest_timeout` 与官方 `pytest_test` 所需 `@pypi//pytest`/`pytest-bazel`/`pytest-randomly`） | 配置与依赖版本变化改变 runfiles/action key；`//:requirements_test` 与 `//:gazelle_python_manifest_test` 把守锁新鲜度（实测 PASS） |
| 每条真机用例的隔离 `HOME`/`XDG_*`/`TMPDIR`（及 `GQT_PERF_BUDGET_DIR` 预算账本目录） | `tests/support/real_godot.py::engine_subprocess_env`（每次调用 uuid 隔离根）；`tests/conftest.py::_see1819_home_isolated`、`_see1819_bazel_lane_defaults` | 进账本仅限生成机制代码与 `GQT_PERF_BUDGET_DIR` 透传实现（`engine_subprocess_env`/`r6_child_env._child_env` 在原 env 存在该键时保留）；每次随机生成的临时目录本身不进缓存键 | 具体随机临时目录是运行期隔离产物：每次独立生成、不入共享状态，不影响确定性结果；Bazel 沙箱 `/var/tmp` 只读故把预算目录指到 `TEST_TMPDIR`（实测修复前子进程 `budget_unavailable`，透传后通过） |
| `--local_test_jobs` 并发度与 `--test_tag_filters` 等 Bazel 调度参数 | `.bazelrc`（快车道 `test --local_test_jobs=8`）；真机命令行/CI job 显式 `--local_test_jobs=4` | 不进账本（Bazel 原生调度参数，不属于被测软件输入；不改 action key） | 暖到 27 `(cached)` 后把 `--local_test_jobs` 4→2 实测 rc=0、27/27 `(cached)`、结果不变（§SPEC-B8③） |
| 宿主 CPU/内存负载、内核调度、GlobalGodotGate 跨进程等待、墙钟耗时 | `gutexec/_perf_probe.py`、`gutexec/_perf_model.py`、`gutexec/perf.py`、GlobalGodotGate | 不进账本（运行期宿主资源状态，非确定性输入；`--local_test_jobs=4` 限并发、`--flaky_test_attempts=1` 抖动即红、每天一次（UTC `0 4 * * *`）全量 `isolation_runner standalone` 巡检兜底） | 真实快照只在运行期影响计划授予与 `jobs_limit_reason`（如 `memory_budget`/`load_budget`），不写入测试输入；同一输入换负载只改变调度不改源码/依赖摘要，缓存照常命中 |
| 用户全局 git 配置 / `KOL_CHECKOUT_TOKEN` 网络凭据 | workflow 的 `git config --global url."https://x-access-token:${KOL_TOKEN}@github.com/".insteadOf`；`tests/support/kol_snapshot.py` 读取本地 KOL 检出/tar | 不进账本（凭据只在仓库获取阶段以环境变量用于 `git_repository` fetch，不落 runfiles、BUILD、缓存内容或测试 env） | 同 commit 的 `addons/gut` 内容摘要不变；`cache/repos` 按内容寻址不存 token；实测 disk cache 与 repo cache 搜 KOL 私有标记命中 0（正向对照 KOL 检出命中 6）；`MODULE.bazel.lock` 不记录本阶段扩展（`reproducible = True`） |
| 仓外 `~/tools/KingOfLikes-Godot/addons/gut` 回退路径与 `PATH` 上其他 `godot` | `tests/support/real_godot.py::gut_addon_src()`（`GQT_FORMS_GUT_DIR` → `GQT_FORMS_GUT_CMDLN` 父目录 → 家目录回退）；`real_godot_bin()`（`GQT_GODOT_BIN` 优先，其次 `PATH`） | 不进账本（真机目标由 `env` 显式传入 `GQT_GODOT_BIN` 与 `GQT_FORMS_GUT_CMDLN`，运行期优先命中显式输入使回退分支不可达） | 沙箱内 `HOME` 指向每用例独立 tmp 目录、`PATH` 无 godot，27 目标全绿（§SPEC-B1）证明未触达仓外回退；原生不设 `GQT_FORMS_GUT_CMDLN` 时候选顺序与行为不变 |
| `src/`、`tests/` 在 runfiles 中的源码树 vs `gqt doctor`/repo-sync 主检出状态、editable 安装 | `conftest.py` 的 runfiles 路径；`tools/gates/gqt_cli`；`src` 各包 `py_tree` | 不进账本（真机/Bazel 测试只在 runfiles 内运行，不读主检出或 editable 安装；`conftest._see1819_propagate_bazel_syspath_to_subprocesses` 只把 runfiles 的 `_main/src` 与 hub site-packages 写进子进程 `PYTHONPATH`） | 同一提交的 runfiles 内容摘要即测试输入；主检出状态与 editable 安装不参与 action key；合并后由 §SPEC-G1 在主检出 `gqt doctor` 兜底 |
| 引擎版本钉保护（回放 golden 的引擎栈版本） | `tests/support/replay_compare.py::_provenance_drifts`、`replay_store.py::capture_provenance`、`tests/unit/recordings/c3r6/*`、`tests/real/test_c3r6_replay_rerecord_see1695_real.py` | 进账本（golden 录制件在 `tests/unit/recordings/c3r6` 经 `//tests/unit:recordings_tree` 进 `data`；`replay_contract` 版本与 provenance 参与比对） | 换引擎 4.6.1 时 `test_c3r6_replay_rerecord_see1695_real` 按设计报 `provenance.godot_version stored='4.6.2…' fresh='4.6.1…'`，是防假绿不变量，不允许删；本单不改回放比对、不重录 golden（补充裁决 3） |
| `replay-fingerprint/2` 回放契约版本与 GUT 版本钉 | `tests/support/replay_contract.py`、`tests/support/replay_compare.py`、`tests/support/replay_store.py`、`tests/support/r6_replay_flow.py`、golden `provenance.gut_version` | 进账本（support 模块在测试 `deps` 闭包；golden 录制件在 `data`；契约版本与 `gut_version` 参与 `compare_recordings` 比对） | SEE-1823 重构后的 `replay_contract` 契约版本与 `replay_compare` 语义投影比对进入测试输入；换 GUT 9.6 不同提交（仍 9.6.0）`gut_version` 不变，换 GUT 版本则重录比对具名拒绝（见 [testing-replay.md](testing-replay.md)） |
| GUT 稀疏子树的 `.gdignore` 与目录布局（KOL 仓历史提交差异） | KOL 仓 `addons/gut/`（`.gdignore` 与嵌套 `gut/**` 副本）；`bazel/real_inputs.bzl` 的 `git_repository` 稀疏规则 | 进账本（`@gut//:gut` 的 `glob(["addons/gut/**"])` 文件集与内容摘要即测试 `data` 输入，含 `.gdignore`） | 选含 `.gdignore` 的正常默认提交（无重复副本被引擎导入）；缺 `.gdignore` 的 `7d418124…` 使 `gut/**` 重复脚本被 Godot 导入导致 8 目标红/超时（实测），故 B8② 定稿使用 `35d46f29…`（flat addon 相同、仅无被忽略副本） |
| Bazel runfiles 路径（`$(rootpath)` 相对路径）与 `TEST_SRCDIR`/`RUNFILES_DIR` | `bazel/defs.bzl` 的 `env`（`$(rootpath @godot_engine//:godot)` / `$(rootpath @gut//:gut_cmdln)`）；`tests/conftest.py::_see1820_resolve_real_input_paths()` | 进账本（runfiles 文件内容进 action key；路径解析属于测试启动代码，随 `conftest.py` 进 deps） | `$(rootpath)` 展开为相对 `runfiles/_main` 的相对路径，测试把 cwd 切到项目/槽位目录后失效（预检实测 `FileNotFoundError`）；conftest 在 `TEST_SRCDIR`/`RUNFILES_DIR` 在场时在启动期解析为绝对路径，原生不设变量零变化（补充裁决 1） |

