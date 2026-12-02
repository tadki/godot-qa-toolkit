# SEE-1684 探索报告 A：KOL 隔离运行器参考实现（只读）

- 来源：Phase 1 只读探索（并行子代理产出，Leader 未逐条复核；标注 ★ 的条目 Leader 另行核实）。
- 对象：工作区检出 `KingOfLikes-Godot`（`a5ea6923`）；行号相对该检出的 `KingOfLikes-Godot/`。
- 零实跑、零写入。路径均相对 `KingOfLikes-Godot/`。

`tests/ci/see1613_isolation_runner.py`，656 行。

## 1. 三个子命令（`main` :610-652）

| 模式 | 参数 | 流程 | 退出码 |
|---|---|---|---|
| standalone :370-384 | `--project-root` `--godot`* `--manifest`* `--out`* `--run-root`（默认 `/tmp/see1613-c3-standalone`）`--timeout` 600 `--slice <批号>:<批大小>` `--aggregate` | :329-367 逐脚本冷启动，每脚本落一条记录，写 `<out>.s<批号>.json` | 批内有红/超时/错误/缺收集即 1 |
| order :419-474 | 同上，`--run-root` 默认 `/tmp/see1613-c3-order`，`--rounds` 2，`--timeout` 900 | :387-401 正序、逆序各 N 轮；每轮按 `CHUNK=32` 分块（:38），一块一个引擎进程 | 五项全 0 才 0（见下） |
| selftest :579-607 | `--project-root` `--godot`* `--out`* `--run-root` `--timeout` 600 | 见第 4 节 | `ok` 为真才 0 |

- `--aggregate` :289-326：读全部分片，每个脚本恰好出现一次（重复或缺口的 exit 2），再按四项计数出总报告。
- 公共守卫 :640-647：`run-root` 必须严格在 `/tmp` 下、且不与 project root 重叠，否则 `REFUSAL` exit 2。
- 读码所见、未实跑：`order_diff_summary` :483-487 写死取 `forward1/2`、`reverse1/2`，`--rounds` 不等于 2 时没有适配。

## 2. 输出 JSON 契约

| 文档 | 字段 |
|---|---|
| `see1613-standalone/1` :306-316 | `summary{scripts, missing, failed, timeout, run_error}`；`scripts[]` 每条 `{script, red, red_pairs, wall_s, rc, run_error, timeout, collected}`；四个 `*_list` 截断到 40/40/20/20 |
| `see1613-standalone-shard/1` :352 | `slice`、`records` |
| `see1613-order/1` :440-458 | `summary{scripts, executed, missing, forward_reverse_diff, aa_unstable, run_error, red_face}`；`rounds{键: red, red_pairs, wall_s, executed_count, missing}` |
| `see1613-isolation-selftest/1` :555-575 | `standalone_polluted_exit`、`order_polluted_exit`、`order_polluted_victim_named`、`order_polluted_diff[:6]`、`order_clean_exit`、`ok` |

- `forward_reverse_diff`：正序两轮红集的并集与逆序两轮并集的对称差（:485）。
- `aa_unstable`：正序两轮互比、逆序两轮互比，不相同的次数（:486-487）。
- `red_face`：所有轮红集的并集条数；正逆序恰好相同的非空红集照样判失败（:436-439）。
- 红集身份是 `(script, name)` 对，同名测试跨脚本不互相顶替（:67-68）。
- 字段实名是 `order_polluted_victim_named`，打印行才写 `victim_named=`。

## 3. 隔离与 fail-loud

- 工作副本（:231-251）：身份 = (HEAD sha, manifest sha256)，写在 `run_root/.see1613-run-root.json`；一致就复用，不一致删掉重建。
- 拷贝方式（:208-216）：`shutil.copytree(symlinks=True)` 真拷贝后 `os.rename`，排除 `.git` 等 10 项（:39-40）。
- 只导入一次（:242-249）：失败即删副本并退出，不静默出跑。
- 进程环境（:95-104）：`dict(os.environ)` 之上覆盖 HOME、XDG_DATA_HOME、XDG_CONFIG_HOME、TMPDIR，每个脚本进程和 order 的每个分块各取一份新 HOME。
- 这份文件里没有清理 `see1613-home-*` 的代码（只有 :204、:247 两处删 `run_root`）。
- 每次运行前先删旧 junit（:107-108），避免陈旧报告。

| 类别 | 判定 |
|---|---|
| missing | junit 的 `testsuite` 名集合里没有这个脚本（:135） |
| failed | 有带 `failure` 或 `error` 子节点的 `testcase`（:58-61） |
| timeout | `subprocess.TimeoutExpired`（:119） |
| run_error | 超时、信号、junit 缺失或解析错，以及「rc>0 但 junit 无红」（:124-131；order 同款守卫 :164-169） |

## 4. selftest 负对照

- 污染对（:493-503）：污染用例执行 `Engine.set_meta("see1619_order_marker", 42)`；受害用例断言 `get_meta(..., 0) == 0`。
- 落点：单独的 `<run-root>-selftest` 副本，注入对写进副本的 `tests/selftest_see1619/`，专用清单只含这两条（:512-526），交付树零注入。
- 流程（:552-576）：standalone 应 0 → order 应非 0 → `diff_list` 里必须出现受害用例名 → 把污染用例改成 `pass` 后 order 应回 0。`ok` 是这四项的合取。
- 能点名受害用例，是因为逆序时受害用例先跑、结果为绿，于是落在对称差里。

## 5. 移植到 gqt

可直接照搬：

- 三模式骨架与退出语义、`/tmp` 守卫、副本身份与导入一次。
- 「rc>0 无红即 run_error」守卫、按对身份比红集、`red_face`、逐轮缺收集检查。
- 分片与汇总的恰好一次覆盖、selftest 四向咬合。

必须换：

- 清单来源：`discovered()` :254-257 只读 manifest 里 `cls == "discovered"` 的条目（285 条，另有 13 条 `support`）。gqt 要换成 pytest 对 `real_godot` 的收集结果。
- junit 解析（:53-81）：换成 pytest 的 `--junitxml` 或报告插件，红集身份换成 nodeid。
- 「同进程」的含义：KOL 是一个引擎进程跑 32 个脚本；gqt 对应的是一个 pytest 进程跑多个文件。逐文件单进程的单跑暴露不了 Python 进程内的状态泄漏，泄漏只有 order 模式同进程才看得到。
- 引擎账：KOL 运行器不记每条用例的拉起次数（隐含每脚本一次）。gqt 的 G1 要「每条用例引擎账大于 0」，需要另接记账手段。

已知的坑：

- 隔离 HOME 下 pytest 装在 user site，会报 `No module named pytest`，须显式带上 user site。
- KOL 的 `python3 -I` 调用方式不能照搬：`-I` 会忽略 `PYTHONPATH`，gqt 要靠 `PYTHONPATH=<树>/src` 绑定被测树。
- shell 自带的 `GQT_GODOT_BIN` 会被 `dict(os.environ)` 继承进去。
- 52 条真机组全量约 13–17 分钟，order 跑 4 轮需要分片。
- forms 用例依赖 `GQT_FORMS_GUT_DIR`，隔离 HOME 下缺省会环境失败。

未核实：

- order 分块是每块新 HOME 而非每轮新 HOME（:152），这是有意的还是顺带的，未查证。

## 消费方接口（只定位）

- CI 作业 `gut-test-state-isolation`：`.github/workflows/ci-gut-tests.yml:91-159`，依次跑 standalone、order `--rounds 2`、selftest，产物传为 artifact。
- `.dev/scripts/see1613_isolation_audit.py:313-343`：只有 `contracts --check` 与 `register` 两个子命令，做清单与当前树的对账，不 import 运行器。
- 运行器的纯函数由 `tests/devtools/test_see1613_isolation_gate.py:20-22` 与 `test_see1613_c4r1.py:17` 做合同测试。
