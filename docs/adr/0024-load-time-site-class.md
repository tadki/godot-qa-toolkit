# ADR-0024：不可插桩且没有映射测试的位点归 `load_time`，不判 `uncovered`

- **状态**：Accepted（按 Owner 2026-12-17 的指示「SEE-1756 的待裁决项一律按默认处理」列入；口径由 Leader 2026-12-17 定稿并派单实现）
- **日期**：2026-12-19
- **关联**：SEE-1754 §SPEC-007（自 SEE-1756 转入）；字段见 [mutation-disclosures.md](../contracts/mutation-disclosures.md)，判定位置见 [mutation-pipeline.md](../architecture/mutation-pipeline.md) §6.1

## 背景

module-scope 语句与声明行上的变异点落在不可插桩的行上：归属地图对它们没有行事实，也就没有测试身份。这些位点拿不到任何测试结论，却被判成 `uncovered`（Leader 2026-12-17 的范围说明，KOL 上有 9 个实例）。`uncovered` 的含义是「该行可执行但没有测试覆盖到」，处置是补测试或修映射；声明行两者都做不了。没有映射层可判的入口上，它们则留在执行面照常执行，结论同样无从解释。

## 决策

- **单列一类**：默认 line / fn 选面下映射层在场时，折叠行不在可插桩集里的位点记 `load_time`，不判 `uncovered`，也不进执行面：不执行、不进执行数、不占 budget、不进 ok 门禁。
- **具名可追踪**：`summary.site_decisions` 里记 `load_time`；`summary.load_time = {count, sites}` 列出这些位点，零位点零键。
- **不落 `no_sites`**：一个文件的全部位点都是 `load_time` 时保留文件记录，带 `load_time` 与 `site_decisions`，不起引擎。
- **判定单源**：串行自规划与并发父层共用同一个覆盖段回调，传入折叠行的可插桩集。卡尺寻址与没有映射层的入口不判，无映射测试的位点照常执行并披露 `no_mapped_tests`。

## 备选方案与否决理由

- **并入 `uncovered`**：否决。两类的处置不同：`uncovered` 要补测试或修映射，声明行补不了测试；混在一起会让 `uncovered` 的处置建议失真。
- **继续留在执行面**：否决。没有测试身份的位点跑出来的结论无法解释，占预算又拖慢运行。
- **在生成期就不产出这些位点的变异点**：否决。算子只管生成是 ADR-0021 定下的分工，生成期过滤等于让算子知道类型与可插桩性；位点仍应出现在计划里，只是不执行。

## 后果与代价

- **收益**：报告把声明行位点与真正的未覆盖项分开，`uncovered` 的数量回到可处置的范围内；预算只花在可能有测试身份的位点上。
- **代价与约束**：`site_decisions` 的取值词表多一个值，消费方要容忍未知值。dry-run 不经覆盖段，`executed_estimate` 仍含这些位点，静态 ETA 因此偏保守。`load_time` 的判定依赖归属地图给出的可插桩集，拿不到可插桩集的入口上这些位点照常执行。
- **钉与文档**：`tests/unit/test_see1754_load_time.py`；现行口径写在 [mutation-selection.md](../contracts/mutation-selection.md)「默认 `--select line`」条与 [mutation-equivalence.md](../contracts/mutation-equivalence.md) 的 `site_decisions` 取值表。
