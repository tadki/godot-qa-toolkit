# ADR-0029：账本 key 内容寻址不可变对象与过渡期组合读门、一次全量回退

- **状态**：Accepted（Owner 裁决与 Leader Atlas 复核裁定分项标注）；第3、4点见 ADR-0031
- **日期**：2026-12-25
- **关联**：SEE-1813（SEE-1794 第 2 块，承接 SEE-1810/1805），PR #137（Draft，`shared/SEE-1805`，`6dfc53a0`）；键形见 [measure-map.md](../contracts/measure-map.md)，制品见 [artifacts-and-cache.md](../architecture/artifacts-and-cache.md)，槽见 [gutexec.md](../architecture/gutexec.md) §2.6

## 背景

单图 `test-attribution/7` 共用一个新鲜标记，定案 4.1/4.4/4.5 要求逐记录自带 key 与有效期。KOL 实测生产 `.gd` 进 BFS 让 90.8% 生产脚本落入单测试闭包（gd 274/helpers 30.8）；而 `truth_select` 直调 `assert_map_fresh` 六面断言，增量对 helper/mock 只刷 `tests_face` 补不齐。槽化使 495 槽键进快照（单行最长 313,285 字符）卡死旧正则，并引起回放身份漂移。

## 决策

核心：不可变账本为归属事实源，兼容图为 fresh 投影导出；过渡读门 = 六面/因素门 ∪ 记录失配，`refresh` 补不齐一次全量回退。除注 Owner 外均 Atlas 裁定：

1. **S2 首写（D8 Owner 2026-12-23 批准）**：`objects/<key>.json` create-if-absent：①同 key 重跑不刷判定/行覆盖/耗时；②校准/全量写回只刷指针与 `meta` 不改对象；③剔除只删指针，旧对象留孤儿不删（GC 后续专项）。输入或 `env_subkey` 变才换新 key，flaky 漏捕输入也留首写；短锁重读合并不丢更新。
2. **key 与超集（R1/DEF-11）**：`key` 哈希 `v`/`identity`/`command`/`inputs`/`env`；五类输入：测试脚本（Gherkin `.feature`）、非生产非 GUT 可执行 helper/mock（BFS ≤2）、`lines` 生产文件、声明文件、测试/首层 helper 非 `.gd` 资源。生产 `.gd` 与 `addons/gut/` 不入 BFS，资源不沿生产下钻，Gherkin 不 BFS，无 hub 截断（GUT 版本归配方）；动态资源盲区按 D16 披露，不补读文件钩子（裁定③），CSV 归第 4 块。
3. **子键与 MEDIUM-3（裁定⑤/S1）**：默认子键 `recipe_hash_pristine`/`report_recipe_hash` 两面（失配带 `field`），第 3 块替换；摘要/子键缓存单次求值共享。MEDIUM-3 由 `ledger_ingest._memoized_env_subkey_provider` 批内按 `(arm, lane)` memo，每批每（臂，车道）求值一次（不跨批；`3c6ffd2c` 探针 2→1、H-1 恢复，KOL 耗时归 QA）。
4. **读门与 `refresh`（R2/R3，I1/I2）**：有 `heads` 走 `_evaluate_fresh`（I1 含六面 fresh），`would_refresh`/`reason` 透传 `plan`（空补 `increment`/`ledger_records_stale`）；复检 `_evaluate_fresh(root, [])` 不回喂 `files`；fresh 才导出，`already_fresh` 缺图零引擎补导出（DEF-7）。补不齐且预算未耗尽只全量回退一次（`_prepare_full_rebuild`），`ledger_records_unfilled_full_fallback` 进 `outcome` 与 `heads.meta` 的 `ledger_fallback` 块及台账；首轮全量不二次，仍 stale 抛 `MapContractError` 不导出（异常附失配）。`export_legacy_map` 自守记录 fresh；`GQT_ATTRIBUTION_MAP_MODE=off` 等不启用（见契约 §1）。
5. **写回与投影（R4/DEF-6/§SPEC-020）**：全量 `prune_arms` 剔消失身份（`gut_fallback` 不动 Gherkin）；增量更 `ran_bases` 与零命中 `lines={}` 清边、剔 `dropped`、Gherkin `invalid` 剔整臂；首次无 `heads` 继承 `before_doc` 未重跑身份并按快照 sha 重算 key 防洗白。只收 `source="probe"`（D7 Owner「按这个来搞」），补 `unattributed_files`（增量只增）、`disabled` `{}`、`baseline_failures_meta` 与有 meta 才出的 `increment`。
6. **查询（D10/D11/D13 Owner 批准，裁定④⑦）**：旧签名零变；`MapView` 加 `line_to_features`，`map_contract` 导出二者（`map_read` 委托；选测键 `res://`，Gherkin 存 `feature_path`）。`view` 拒绝附 `.mismatches`/`.stale_records`；`line_to_features` 保留命中并标 `expired_*`/`stale`/`gherkin_stale`（夹具 `script_windows` 单列）；`select_tests` 出 `scripts`/`expired_unfilled`/`sources`（`record`/`declared`/`static`）满足 I-A/I-B（键表见契约 §4）。
7. **隔离与耗时（D12 Owner 批准）**：固定槽增量实拷不硬链、单槽租约（600s `GateWaitTimeoutError`），锁序「槽租约 → `GlobalGodotGate`（真实根）」不嵌账本锁；独立 `HOME`/`TMPDIR`/`XDG`（增量 `mkdtemp`），驻留微秒写 `attr-durations-latest.json` 供 `duration_s`，`ATTRIBUTION_ALGO_TAG` 不变。

## 备选方案与否决理由

- **同 key 覆写**：否决，破坏不可变与并发读安全。
- **读门只看记录 key**：否决（R2），与 `truth_select` 死循环；放宽归第 3、4 块。
- **生产/GUT 进超集或 hub 截断**：否决，90.8% 闭包、漏 mock、GUT 28 输入回放互斥（DEF-11）。
- **运行时读文件钩子**：否决（裁定③），盲区按 D16 披露。
- **早退回填 / 假 `fresh=True` / 回喂 `files`**：否决（R3），违 I2。
- **硬链槽 / 全拷 / 自动 GC 孤儿**：否决，硬链穿源树、全拷违 D12、删孤儿伤读者。

## 后果与代价

- **DEF-10 15 个无消费方诊断键**（`arms.gut_full` 不投影，其余三项已补见决策 5）：`arm,attributed_hit_events,attributed_rate,files_with_unattributed,lanes,script_hit_events,script_rate,unattributed_hit_events,unattributed_hotspots,unattributed_phases,unattributed_rate,unmapped_count,unmapped_script_count,unmapped_script_indices,unmapped_test_indices`（`src/` 无消费方读）。

**D-016/D-017（Owner 2026-12-25 10:54，`01a2ab17-318c-7edb-b429-7d85cac8baf7`）**：

- **D-017**：`.qa-cache/gqt-exec-slots`、`.qa-cache/gqt-canonical-backups` 入 `PRUNE_GLOBS`（剪出快照，含 `-<uid>` 备份前缀，Atlas 并入）；`.qa-cache/ledger-v1/` 入 `_FINGERPRINT_SKIP_PREFIXES`、`.qa-cache/attr-durations-latest.json` 入 `_FINGERPRINT_SKIP_FILES`（入快照不入指纹，含 `wall_ts`/`duration_s`），该两路径补入 `content_classes` 两类；指纹回 31 键。
- **D-016 重录**（`3a21bc9d` 自 `06ec82ee`+`c5a458a7`，`PROVENANCE.md` 同提交）：`base_counts`（19/12/7/0）与 `case_data` 不变；`case_b` 27、`case_e` 37 不变；`case_d` 51→46，少索引 25～29 的 5 条（`measurement_gut`×2、`hits_merged`、`attr_merged`、`registries`，DEF-8 关）；快照 131→137（账本 5+耗时 1，另 `gqt-mutation-resume-v2` 增删 19），指纹 31 键仅地图内容更新。
- **`PROVENANCE.md` 措辞**：「全部输入 ∈ 快照键集」精确应为**「文件输入全部 ∈ 快照键集」**：`decl_deps` 即保留键 `"\u0000decl_deps"`（列表摘要），非文件输入。不改 `tests/`，以此为准。
- **线性化与回放**：`normalize_text` 拆 tail 匹配 + `_sub_slash_prefix`（等价差分见证）；测试支撑 `realign_ledger_toolchain` 对齐账本工具链哈希、key 与指针（§SPEC-018，产品零改），旁读注册表不占录制条目（DEF-5）。

**D-018 老函数披露（Owner 2026-12-25 17:15「老函数不管。我们这一期的问题处理完了就可以」，`01a2ac7b-af95-7918-981b-83feecaeb95d`）**：

- §SPEC-012 只治**本 PR 新增函数**（CRAP≤8.0，自测达标终值归 QA），老函数不治。清单自 `tidy2-scope.md`（DoD 会话 c 下超标项，对 `2bdba543` 的 cc；括号 cc）：
- C 组 `arms.py` 3 个（cc/c/CRAP）：`run_gherkin_flow(14/0.0278/194.10),_shard_run_reps(13/0.4146/46.90),execute_arms(4/0.0667/17.01)`。
- 未触碰旧函数 60 个：
  - `measurement/arms.py`（25）：`_arm_gate(15),_arm_doc(12),_gherkin_uninstrumented_comparison(12),_gate_ctx(11),_scan_shard_problems(11),_arm_reconcile(10),_classify_rep_problem(10),_classify_invalid(10),_arm_state_block(10),_apply_gherkin_comparison(10),guard_gut_face_not_fully_excluded(9),_scan_shard(8),_lazy_baseline_merge(8),_gherkin_groups(8),_finalize_shard_scan(7),_new_pairs_after_absorption(7),_observed_failed_keys(7),_route_gherkin_new_pairs(7),_lazy_absorbed_names(6),_compile_into(5),_lazy_absorption_meta(4),_classify_suspected_intolerance(4),_gherkin_error_result(4),_gherkin_name_to_key(4),_suspected_draft(3)`
  - `measurement/increment_runner.py`（4）：`_red_feature_keys(15),_scenario_map_from_manifests(10),_gut_row_apply(7),_failing_scenarios_backfill(6)`
  - `attrmap/map_source.py`（12）：`_build_gate_fail_reason(13),validate_refresh(12),gherkin_disclosure(12),_persist_intolerance_draft(11),tests_for_target(10),_intolerance_annex(8),_gherkin_arm_hits(8),_gate_evidence_summary(6),tests_face_drift(6),load_map(6),_script_names(5),_segment_exempt_from_refresh(5)`
  - `measurement/shadowio.py`（12）：`_read_hits_merged(13),_accumulate_attr_lines(12),_shard_groups(10),_deref_walk_inner(8),_accumulate_registry_lines(7),_shadow_copy_tree(6),_deref_shadow_symlink(6),_shadow_deref_links(5),_prepare_shadow(4),_force_rmtree(3),_deref_unreachable_link(3),_deref_copy_target(3)`
  - `attrmap/map_status.py`（4）：`_collect_factors(11),_feature_face_drift(10),_dropped_residue_factor(8),map_preview_state(8)`
  - `attrmap/map_contract.py`（1）：`_resolve_map_parallel(8)`
  - `attrmap/map_view.py`（1）：`_assert_no_dropped_residue(8)`
  - `measurement/probe_templates.py`（1）：`_patch_autoload(6)`

- B 组 6 个被触碰旧函数同属老函数移出（未拆）：`map_contract.py::_refresh_locked(14)`、`increment_runner.py` 的 `execute_rerun_scripts(13),_gherkin_leg_execute(13),_gherkin_leg_readback(13),_gherkin_leg_compile_suite(8)`、`map_read.py::view(9)`。

**R-2、R-1 与其余披露**：

- **R-2（归 SEE-1806）**：provider 单次求值内配方面同一文件重复哈希 2～4 次（`fresh_recipe_hash`/`current_report_recipe_hash` 各跑 `build_recipe`，属 `toolchain_face`/`recipe.py` 既有实现）；不加缓存因改新鲜度语义，H-1 逐路径 `sha<=1` 不可达。附带 `_heads_lock` 宽捕 `OSError`（登记不做）：真实 IO 错误也重试超时（30s）抛 `MapLockWaitTimeoutError`（收窄改异常次序，交 SEE-1806）。
- **R-1（范围外不改）**：`measurement/recipe.py` 的 `_probe_toolchain` 模块级 `_TOOLCHAIN_CACHE` 使首次 `build_recipe` 裸跑 `godot --version`，`tests/unit/test_gherkin_hardener_see1624.py` 的 `test_measure_arm_validator_precedes_business_fanout` 冷缓存单跑触发探针进 spawn 守卫；`2bdba543` 同现，全量绿。
- **磁盘回收**：崩溃遗留的 `runs/<run_uuid>` XDG 代码不清，按 mtime 阈值（>24h 且非活跃）离线清理；增量异常 `mkdtemp` 同理。DEF-12～21 均修复经 Revy 复验关闭。
- **LOW-4 不做 6 项**：①`read_heads`/`read_object` 坏 JSON/`OSError` 返 `None`；②悬空指针不入 `expired_unfilled`（读门报 `object_missing`）；③`_GUT_ADDON_PREFIX` 未 `casefold`；④写回多次取锁不合并；⑤`_object_path` 拒绝面不扩（仅拒空、`/`、`.`、`..`）；⑥增量 Gherkin 腿保 `GherkinRunError`。（另 5 项清洁已做。）

**边界与核对**：

- **保真与基线**：7 个既有测试仅保真修复（替身按 `--path` 执行根取证、`shutil.copyfile` 钉）不删不放宽；LOW-3 补判别、DEF-3 钉有效。`increment.py`、`attribution.py`、`cli_measure_map.py`、`truth_select.py`、`risk/map_measure.py`、`testscan.py` 0 diff；门禁基线（`_CROSS_DOMAIN_BASELINE`、`seam_baseline_see1773.json` 等 5 项）零改；MEDIUM-2 归第 4 块。
- **边界**：SEE-1806 接三层子键、按子键收窄读门、R-2/`_heads_lock`；SEE-1807 接 4.3 选测、插桩收窄、删文件清记录（留 `remove_rel_data_from_records` 等原语）与 CSV；全量回退为过渡保底。合并后同步 Multica 文档模块。
- **核对**：I-A/I-B、I1、I2 成立，旧消费方零改。harden `6dfc53a0` 29 位点全杀（只改 tests）；全量 `not real_godot`、CRAP/覆盖终值、KOL 耗时与真机 `matches_stored` 归最终 QA。
