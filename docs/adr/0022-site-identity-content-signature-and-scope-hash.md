# ADR-0022：位点身份只用内容签名与 scope 哈希，不用绝对行号

- **状态**：Accepted（原则为 Owner 2026-12-16 裁决「差分复用的每一项都必须实际起作用」；具体口径由 Leader 2026-12-17 裁定并派单实现）
- **日期**：2026-12-17
- **关联**：SEE-1756（PR #127）；修订 [ADR-0004](0004-stable-id-and-scope-granularity.md) 的 D3，配套 [ADR-0021](0021-differential-reuse-convergence-and-equivalence-ledger.md) 的 D3

## 背景

ADR-0004 的 D3 把「全签名五元组（line、column、kind、original、mutated）加 scope hash」作为复用前的身份校验。scope 哈希是函数 span 文本的 sha1，与绝对行号无关；stable id 里的 `#n` 是 scope 内的扫描序号，也与绝对行号无关。于是出现了与 D3 初衷（「粒度太粗，改一行就要重跑一大片」）相反的行为：

只在函数 a 里插两行，函数 b、c 的文本逐字节没变，它们带证书的已杀位点却全部按 `signature_drift` 重跑。原因是校验里含绝对行号，行号一移，后面的位点全部对不上。Leader 的纯函数探针在 `52998a1` 上复现了这一点；把绝对行号从比对里拿掉，同样的输入就是 `reused:killed`。stderr 还逐位点打一行告警。

后果是「改一个函数只重跑这个函数」只在原位等行数改时成立。修幸存者常常要加行或删行，之后的整文件运行会把该函数之后的所有已杀位点重跑一遍，付出的都是无信息增益的重跑。项目等价账本也受同一问题影响：登记按绝对行号匹配位点，插行后已登记的等价位点变成 `site_not_found`、重新冒出。

## 决策

- **复用前的身份校验不再含绝对行号**。`FULL_SIGNATURE_KEYS` 取 `column`、`kind`、`original`、`mutated` 四项，`scope_hash` 保留为唯一内容锚：scope 哈希相同即函数文本逐字节相同，加上 scope 内序号 `#n`，就是同一个变异体。`ops.site_fields_equal` 是三处比较（差分签名、账本的序号匹配与六项匹配）的唯一实现，键由调用方给：差分复用传这四键，账本传含 `operator` 的五键，旧账本的六项全等（含行号）保持不变。
- **项目账本的匹配键与差分同一套**。登记桩 `summary.registration_stubs[]` 每项带 `site_index`（stable id 里 scope 内的 `#n`）。`match` 里有 `site_index` 时按 `scope_id`、`site_index` 加内容签名定位，行号只用于展示，定位到之后仍要求 `scope_hash` 等于登记时的；没有 `site_index` 的旧条目退回六项全等（含行号），schema 不升。
- **失效口径不变**：列、算子或文本变了仍是 `signature_drift`（差分）/ `site_not_found`（账本）；scope 哈希变了仍是 `scope_hash_drift` / `function_changed`。只动行号不算失效。
- **`OPS_VERSION` 不升**。条目格式没变，新口径只会多复用、不会少跑。
- **同 scope 内新增位点使序号后移时按「不能证明是同一位点」保守照跑**，不把别的位点错认成登记过的那个；同 scope 内两处内容相同的位点靠 `#n` 区分。

## 备选方案与否决理由

- **保留绝对行号**：否决。它与 D3 的初衷相反，插行删行后没改动的函数被整段重跑，属于本 issue 要消灭的「某项复用实际没生效」。
- **改用 scope 内相对行号**（`line − scope_start`）：也能消除行号位移问题，但需要给条目新增一个字段或改 schema，收益与去掉行号相同。scope 内序号已经能区分同 scope 内内容相同的位点，相对行号没有额外信息量，不取。
- **同步升级 `OPS_VERSION`**：否决。条目格式没变，升版只是再付一次全量重跑，没有收益。
- **项目账本继续按绝对行号匹配**：否决。那会让插行之后差分不重跑了、已登记的等价位点却重新冒出，是同一问题的两半。

## 后果与代价

- **收益**：插行删行后，没改动的函数照常沿用，不再整段重跑；stderr 不再逐位点告警。已登记的等价条目在插行后仍然生效，不用取新桩重登记。等行数改与插行删行的行为一致，场景②（改一个函数）在真实改法下也成立。
- **代价与约束**：复用判定少了一道行号条件，安全性由「scope 哈希 + scope 内序号 + 其余四元」保证：同 scope 内两处内容相同的位点靠序号区分；序号后移按不能证明处理，照跑。项目账本旧条目没有 `site_index` 时退回含行号的匹配，行为不变。寻址侧的 stable id 文件标签在绝对与相对两种形态之间归一为项目内相对路径再匹配（`planner.selection_preview`），真 stale 仍报原文具名失败。
- **钉与文档**：`tests/unit/test_diff_matrix_see1420.py::TestSignatureDrift` 的行漂移钉改为沿用，`docs/architecture/mutation-pipeline.md` §6.1 的「位点内容签名漂移」行改为内容签名加 scope 哈希，ADR-0004 的状态行只改一行；账本的匹配键写在 [mutation-equivalence.md](../contracts/mutation-equivalence.md)。
