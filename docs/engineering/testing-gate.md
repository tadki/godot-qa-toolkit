# 测试侧约定：运行态门 standalone

本文讲真机组的正式跑法：运行器逐条独立进程冷跑、本机一条命令分片并行、聚合退出
门、显式失败与耗时表。车道归属见 [README.md](README.md)；在 CI 上跑同一套门的
真机 CI 门见 [testing-ci-gate.md](testing-ci-gate.md)。

## 运行态门：standalone

入口是 `tests/ci/isolation_runner.py`，只有 `standalone` 一个模式（Owner 2026-12-05
裁决）：真机组的 70 条用例（运行时 `--collect-only` 实测条数，见下「真机条数实测」）**逐条独立进程冷跑一遍**，每条用例配全新的 HOME / XDG /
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

输出摘要（`pyproject.toml` 的 `addopts` 已带 `-q`，叠加 `-q` 后输出「文件: 条数」汇总而非逐 nodeid）：计数区共 **26 行**（首行 `tests/bdd/test_see1550_forms.py: 9`，末行 `tests/unit/test_spec053_gut_dirs_res_form_see1656.py: 1`），各行条数求和 = **70 条**（当前运行时收集条数），文件数 = **26 个**；后附的 warnings 区不改变收集条数与退出码。同一收集口径由 S1 守卫 `tests/unit/test_atomization_lint_see1658.py` 的 `MARKED_COUNT_PIN = 70` 钉死。按 Owner 口径，`pytest -m real_godot` 只是开发者便捷跑法，正式验收以本节 `standalone` 聚合为准。

**挂载位置：有真实 Godot 与 GUT addon 的宿主上，于 QA 最终头执行；CI 里由真机 CI 门
跑同一套（定时每天两次：北京时间 12:00 与 20:00，加手动 `workflow_dispatch`，不随 PR/push 触发，且非合并闸口必需检查；详情见 [testing-ci-gate.md](testing-ci-gate.md)）。** 运行器每次从 `--project-root` 按内容供给一个无 `.git`、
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

**本机一条命令，分片并行。** 不带片号参数时，运行器按耗时表把 70 条真机收集用例分片，在本机并行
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

**看结论。** 聚合绿时打印一行判定，退出码 0（下行为判定行形态示例，`nodeids` 等于当前收集面 70，`version_only` 等披露计数按实际运行填写）：

```text
nodeids=70, failed=0, timeout=0, run_error=0, engine_ledger_zero=0, not_collected=0, version_only=1, g5=0, g4=0, g6=0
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
现值 **65 条**（`jq length` 实测），而当前真机组运行时收集面为 **70 条**：表内 65 个键全部在
当前收集面内（无表外旧键），另有 **5 条**用例不在表中（`test_see1726_caliper_parallel.py`
4 条与 `test_see1756_baseline_dirty_real.py` 1 条，2026-12-23 差集实测）。分片按它做 LPT 均衡：
用例按耗时降序逐个放进当前累计耗时最小的一片，每条恰好落一片；耗时相同的按 nodeid
字典序定稳定序。按仓内现表加 5 条缺省 30 秒权重计算，8 片计划负载在 **185.5 到 191.76 秒**
之间，合计 **1500.12 秒**（实测：用 `tests.ci.isolation_contracts.duration_balanced_plan`
对 70 条 nodeid 与现表纯函数求和，未启动引擎）。表内最大权重为
`test_double_hang_kills_with_registry`（131.3 秒），三条重录比对为 78.0 / 69.6 / 52.1 秒。

- 表里没有的用例按 30 秒的缺省权重入片，并在 stderr 具名列出（`PLAN: missing
  durations for N nodeid(s), using default 30s: [...]`），不致命；不带 `--plan-file`
  时全部用缺省权重。真机用例有增减时更新这张表。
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
最后一行的条数应与真机组运行时条数一致（当前收集 70 条；仓内现表为 65 条、差 5 条待下次 CI 工件刷新，刷新后应等于 70 且上方 `diff` 无输出）。
