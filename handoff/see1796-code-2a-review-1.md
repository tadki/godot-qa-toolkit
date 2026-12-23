# SEE-1800 Code 2A 第 1 次复核意见（不达标，2A scope 不达标计数 1/3）

- **复核对象**：`shared/SEE-1796` 提交 `6944e7c7`（`08e99619..6944e7c7`，39 个文件，**+1256/−122**；线性 1 个普通提交，无 merge commit、无改写）。
- **复核方式**：逐行阅读 src 与 tests 全量 diff；仓库外以 `python3 -I -B` 重跑 R1 的三个取证脚本（模块本体未回退）；另写 `see1800-2a-review-probe.py` 对 2A 新接的单源与披露做定点取证（`python3 -I -u -B`，输出见 `see1800-2a-review-probe-output.txt`）；`ruff check --select F821 .` 通过。核对 RED/GREEN 附件。没有重跑测试套件（实跑归 QA）。
- **结论**：不通过，高 2 项、中 3 项、低若干。接入骨架、预算隔离、dry-run 零写入、失败信封与既有假池兼容都已就位；不达标集中在 `jobs_cap` 单源口径、`summary.perf` 披露失真且用例把失真钉成期望、`--jobs 1` 计价档、以及决策逻辑落进业务域新模块。

## 一、已确认做好（返修不要回退）

- **0 行改动面核实通过**：`planning.py`、`executor_impl.py`、`testscan.py`、`merging.py`、`reporting.py`、`runner.py`、`worker_channel.py`、`test_gut_run_exec_see1706.py` 与 `_FILE_LENGTH_BASELINE` 均为 0 改动（`git diff` 实证）。
- **既有假池兼容**：24 处补的 `submit` 与原 `map` 语义对应（执行型跑 `fn(item)`，桩型保桩产出并登记，序号由 `h.dispatch` 保序）。
- **预算隔离与白名单**：`tests/conftest.py` 的 autouse 预算目录隔离（子进程继承）与 `real_godot` 例外保留真快照但仍隔离预算目录已具备；`SUMMARY_ADDITIVE_KEYS` 与 `test_see1756_summary_keys.py` 同步登记 `"perf"` 且负对照逻辑未动；`perf.reset_snapshot_cache()` 公开名清理缓存有效。
- **dry-run 与失败信封**：dry-run 两态零写入（根不存在不建；预建前后文件列表与逐文件 sha256 不变）与 `plan_id` 不被污染有测试覆盖；`budget_unavailable` / `budget_wait_timeout` 的 CLI 出口为 `exit 1`、stdout 单 JSON、`failures[0].reason` 短码；`Budget*` 异常仍继承 `PerfError`（`RuntimeError` 子类），不会被 `GateWaitTimeoutError` 截住。
- **既有测试按 §SPEC-018 的数值收紧是对的**：16 核 D=6、8 核 D=3、`--jobs 1`→1、`default_jobs(0)`→1 符合批准的 25% CPU 余量（§SPEC-008 只要求不超过原 CPU 公式，§SPEC-018 的 6 包优先于 §8.3 旧的 `D=8` 假设）。`test_cost_priors_see1571.py` 4 核改 16 核保住了并行场景测试意图。返修时保留这些断言并通过。
- **R1 无回退**：R1 三个取证脚本在本提交上全部通过（三种启动方式真池、升档保持、先验对齐、预览只读）。

## 二、高项

### 高 1：`jobs_cap()` 不是动态上限，与 `default_jobs` 不同源（§SPEC-008）

- 位置：`mutation/perf_gate.py:59-63`（`jobs_cap()` 返回 `env_cap` 原值或 `static_jobs_cap()` 纯 CPU 公式）、`executor.py:130-141`。`default_jobs` / `effective_jobs` 直接调 `dynamic_default_jobs`，不经过 `jobs_cap()`。
- 实证（探针 P1）：
  - 受限快照（16 核、avail 13000，动态 D=1）下 `executor.jobs_cap() = 8`，而 `default_jobs(None) = 1`。`jobs_cap()` 不是 `default_jobs` 的上限。
  - 设 `GQT_MUTATION_JOBS_CAP=999` 时 `jobs_cap() = 999`，远超 D=1，手工 env 覆写口没有被动态上限封顶。
- 违反 §SPEC-008「动态上限由 `jobs_cap()`/`default_jobs`/`effective_jobs` 单源驱动，默认值、显式 `--jobs`、env 覆写均不超动态上限」，以及关键决策 Owner 目标③（env 手工并发上限口同样受上限封顶）。
- 期望：
  - `jobs_cap()` 返回动态上限本身（env 设合法正值时 `jobs_cap` 与 `D` 的合成口径写清楚，并保证 `jobs_cap()` 不超动态可用上限、`default_jobs` 的上限与 `jobs_cap()` 一致）。
  - `default_jobs`/`effective_jobs` 经 `jobs_cap()` 同源链路计算，使 `monkeypatch.setattr(executor, "jobs_cap", ...)` 这类既有缝仍对 `default_jobs` 生效（实施计划 §4.6 与 §SPEC-008 要求保留 monkeypatch 缝）。
  - 补用例：受限快照下 `jobs_cap()` 本身被压到 D（不是 8），env 设 999 也不超 D，`--jobs 1` 仍恒 1。

### 高 2：`summary.perf.plan.effective` 披露失真，且新用例把错误组合钉成了期望（§SPEC-011 / §SPEC-008）

- 位置：`perf_gate.py` 的 `pool_plan` / `preview_block`（把已钳后的 `jobs` 作为 `units` 传入，不传 `requested_jobs`）与 `attach_gate_disclosure` 的 `dynamic_bound` 分支（事后改写 `block.plan.effective.reason`）。
- 实证（探针 P2、P3）：
  1. 显式 `--jobs 999` 被 `default_jobs` 钳到 6 后，`pool_plan(6)` 的 `effective` 是 `{requested: 6, granted: 6, clamped: False, reason: None}`。用户的请求值 999 与「被压小」在计划块里完全丢失。`tests/unit/test_see1796_entry_caps.py:951` 专门断言 `s["perf"]["plan"]["effective"]["clamped"] is False`，把失真钉成了期望。
  2. 默认模式动态压小时，事后改写 `reason` 产生 `{now: 1, granted: 1, requested: 1, clamped: False, reason: "memory_budget"}`——`clamped` 为 `False` 却给了非空原因。同文件 `test_library_direct_call_budget_constrained` 钉住这个矛盾组合。
- 另外，`build_plan` 原生支持请求参数 `requested_jobs`（会算 `requested_total = max(units_sum, requested_jobs)` 与 `clamped`、`reason`），只是 `pool_plan` 没有传。
- 期望：
  - `pool_plan` / `preview_block` 把原始 `requested_jobs` 透传给 `ask`，由 `ask`/`build_plan` 原生计算 `effective.requested`、`clamped`、`reason`；删除事后改写 `eff["reason"]` 的代码。
  - 修改上面两个用例：显式被压小时断言 `plan.effective.clamped is True`、`plan.effective.requested == 999`、`plan.effective.reason` 非空且与 `jobs_limit_reason` 原因一致；默认被压小时断言 `clamped is True` 且 `reason` 与之一致、旧键 `jobs_limit_reason` 按 T02 零增量。
  - dry-run 预估一致性用例（`test_dry_run_preview_matches_real_run_same_snapshot`）改成「dry-run 的预估并发」与「同固定快照、同原始请求的实跑侧预估（`default_jobs`/`effective_jobs` 口径）」对照，而不是和同一个 `pool_plan` 公式自比。
  - 测试触发面用 `executor` / `perf` / `cli` 公开与既有面，不 import `perf_gate` 内部函数（否则修前基点跑出的是 ImportError/AttributeError 而非断言 RED，也不符合中 2 收敛胶水方向）。

## 三、中项

1. **`--jobs 1` 没有统一走串行档 `mutation_serial`，串行租约未贯穿整段执行**。
   - 位置：`executor.py` 的 `serial_real`（只包住 `_impl_fast_path` 就释放，`fast` 为 `None` 落到后续 `_impl_serial_gate` / `_impl_parallel_envelope` 时串行租约已不在，外层披露也丢失）与 `_impl_parallel_envelope` 的 `pool_plan`（多文件 `--jobs 1` 走 `entry: mutation` 池档，单价 5376 而非串行档 2688）。
   - 违反关键决策「`serial_mutation` …用于 `--jobs 1` 串行」「`--jobs 1` 必须走串行档」。违反 Owner 目标②/③ 的「`--jobs 1` 语义」配套计价口径。
   - 期望：所有 `--jobs 1` 真跑路径（单文件、多文件、库直调、卡尺串行）统一在**整段执行**（直到结果收口前）持一份 `mutation_serial` 档租约并挂 `summary.perf`，不与池档混用或重复扣账；补多文件 `--jobs 1` 断言租约档为 `mutation_serial` 且整段持有（`mutation_serial` 走 1 个 worker 上限）。
2. **性能决策规则落进业务域新模块 `perf_gate.py`，且 `executor.py` 顶到 799/800**。
   - 位置：新增 `mutation/perf_gate.py`（288 行，含 env 解析、`jobs` 宽度决策封装、`refine_reason` 原因码优先级、采样 `fits` 读取、池/租约计划构造）。同时 `executor.py` 为 799 行（派单与实施计划 §4.5 要求 <790，现 0 行余量）；`perf.py` 783 行，并新增了带业务域名的公开函数 `mutation_cap_fits`。
   - 违反 Owner 第 4 点（性能代码收敛一处、其它模块只 import `gutexec.perf`）、§SPEC-017 唯一公开入口、§SPEC-022「『开几路、等多久、留多少余量』的决策全仓只在 perf 内」。把「开几路、为什么钳」写进 `mutation/` 下的模块，正是这条原则要杜绝的分散。
   - 期望：
     - 决策规则（宽度公式、env 封顶与 D 的合成、原因码判定、预算请求构造、计划消费换算）收回 `gutexec` perf 体系，实现放 `_perf_model.py`（纯函数）/`_perf_run.py` 等私有件，统一经 `perf` 公开入口暴露；`executor.py` / `caliper_parallel.py` / `cli_mutation*.py` 只做薄调用与参数传递。
     - 不把 `mutation` 写进 `perf` 的公开函数名，也不新设业务域决策公开模块作为替代入口；`perf` 公开函数保持业务无关。优先复用 `ask`/`hold`/`Hold` 与通用纯函数参数承载，不随意扩对外 schema 顶层键。
     - `executor.py` 降到 ≤784（<790），`perf.py` 留有合理余量；全部文件 <800，`_FILE_LENGTH_BASELINE` 不动。
3. **E4a 新增 5 条的 Leader 复核结论**（`tests/unit/seam_baseline_see1773.json`）。
   - 派单原口径是「E4a 不得新增」。按仓库契约「先走公开入口，确需直接引用时经 Leader 复核」逐条裁定：
     - 准予 4 条：`_worker_pool`、`_pool_factory`（设计 §10.1-4 明定的池工厂 patch 面，用于替身池验 `max_workers`）；`_run_baseline_snapshot`、`runner._run_gut_on_project`（既有 21 个测试文件共用的避免真机负载缝，确需）。
     - 不予登记 1 条：`caliper_parallel._merge`。理由见下（用例本身在桩里自证），改掉测试后从基线摘除这一条。

## 四、低项

- `test_caliper_pool_capacity_consumes_plan`（`test_see1796_entry_caps.py`）：把 `_merge` 桩成硬编码 `{"executed": 3, "jobs": 3}` 再断言 `result["summary"]["jobs"] == 3`，断言的只是桩输出；末尾 `jobs_limit_reason in ("jobs_cap", "mutation_sites")` 把两个不同语义的码并列作或断言，判别力弱。改为不桩 `_merge` 的执行型假池（或调用真实汇总路径），断言精确值（`jobs_limit_reason` 给一个确定值）。
- 交付统计口径不一致：`git diff --stat 08e99619..6944e7c7` 实测是 39 文件 **+1256/−122**，交付写 `+431/−122`（漏算了 3 个新文件共 825 行，正文却又把新文件列进 `src 7` 清单）；`perf.py` 行数写 785、实测 783。下次直接贴 `git diff --stat <base>..<head>` 原样输出。
- 文案过时/格式：`conftest.py` 的 `_perf_budget_isolated` docstring 写「使动态上限等于原 CPU 公式口径」不准确（25% 余量下是 6/3/1）；`test_see1564_hardener_strengthen.py:320` 上方 docstring 仍写「缺省 cap 恒 2，钳制摘除即 1 红」与改后断言不符；`cli_mutation_run.py:166` `_caliper` 行有连续多空格。顺手更正，不降低任何断言强度。
- 纪律偏差（已如实申报两次 `python3 -c`/heredoc）：接受申报，后续一次性 Python 一律落独立脚本文件执行。
- 修前 RED 覆盖不全：本轮只给了 2 条基点探针 RED（`2a-red-probe.txt`，这两条有效）。本次返修的每个高/中项，用修前提交 `6944e7c7`（其中 `--jobs 1` 串行档计价/租约贯穿等相对基点已实现的点也可用基点 `08e99619` 经公开缝）跑出新断言失败作为 RED，连同 GREEN 输出一并附件交付。因高 2/高 1 要求改测试，凡是「修前误钉了失真期望」的用例，写明新正确期望在修前代码上失败的输出。

## 五、关于组合运行中 1 项偶发 `peak concurrent grants 2 > real cap 1` 的结论（不打回产品代码）

- 读了 `tests/integration/test_see1796_cross_process_budget.py` 的 `test_six_children_no_oversell_and_sigkill_recovery` 与 `_child_hold`：区间起点 `got.touch()` 在 `perf.ask`（已获批租约）之后，终点 `done.touch()` 在 `with perf.hold` 退出（已释放租约）之后。两个文件 mtime 都在真实租约窗口外侧，6 个 spawn 子进程高负载下毫秒级调度抖动会挤出几毫秒的重叠，被算成 `2 > 1`。`real_cap` 按 4 核算为 1。
- 账本在协调锁内按 flock 判活与批准，这不是账本超卖的证据（Leader 未重跑复证，实跑归 QA）。
- 处理：列入 2B 顺手做的一处**仅限测试打点**的小修正（不改产品逻辑、不放宽断言强度）：把结束时间记录在 `with perf.hold` 块内（释放前），起点紧贴租约生效处，避免 QA 最终头被测量假阳性卡住。本轮 2A 窄修不用动这个文件。

## 六、带入 2B 的必带项（本轮不做，不丢）

1. 双臂退串行后计划内生效 `arms_parallel` 标记的消费与披露（接 `measure run --arms-parallel` 时落地）。
2. 先验三处采样点接入 `record_prior_sample`（`/proc` 读取只在 perf 内部文件，业务侧只调公开名，样本不进 stdout JSON）。
3. 其它命令接入时 `summary.perf` 的 `plan.effective` 必须保留真实用户请求值与真实 `clamped`/`reason`（按本意见高 2 的口径，不得再把失真落进其它命令）。
4. 上面第五节提到的集成测试打点小修正。
