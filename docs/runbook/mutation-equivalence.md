# mutation — the equivalence ledger

## When to use

Read this when a mutant survives but should not count as a defect: either gqt's
built-in rules already cover it, or you want to register an acknowledged
equivalent mutant in the project ledger so it stops being executed and shows up
in the report for review. For verdicts and reuse, see
[mutation-verdicts.md](mutation-verdicts.md); for the other summary keys, see
[mutation-output.md](mutation-output.md). Field-level definitions are in the
[machine contract](../contracts/mutation-equivalence.md).

## Prerequisites

Same as the main volume: [mutation.md](mutation.md) "Prerequisites". A guard
test's green/red verdict is only provable when the verdict baseline comes from
the attribution map (the default `GQT_MUTATION_BASELINE_SOURCE=map`). Under
`GQT_MUTATION_BASELINE_SOURCE=cold` guard checks cannot be verified and are
reported as `guard_test_unverified`.

## Typical examples

```bash
# See what the ledger pruned and what each site decided (dry-run, zero GUT;
# needs a usable attribution map — the plan_only form has no site decisions)
gqt mutation src/save/save_manager.gd --project-root . --dry-run \
  | jq '.summary.site_decisions'

# Register an acknowledged equivalent site, then check that it takes effect
gqt mutation src/save/save_manager.gd --project-root . 2>err.log >run.json
jq '.summary.registration_stubs[] | select(.line==42 and .mutated=="<=")' run.json

# After editing .gqt-equivalents.json, run again and read the two ledger keys
gqt mutation src/save/save_manager.gd --project-root . \
  | jq '.summary | {equivalent_registered, equivalent_ineffective}'

# Audit: disable the whole ledger (system and project entries) for one run
GQT_MUTATION_EQUIVALENCE=0 gqt mutation src/save/save_manager.gd --project-root .
```

## System entries

Nine rules ship with gqt, are read-only to projects, and match by pattern. They
all belong to `language_semantics` and are `accepted`. The operand type has to be
statically decidable: same-file declarations (members, parameters, locals, `for`
loop variables, literals) and, for project classes registered with `class_name`,
member annotations in that class's script. Undecidable operands keep every
variant.

| Rule | Prunes | When it applies |
|---|---|---|
| `EQ_AOR_STRING_CONCAT` | `-`, `*`, `/` on a string `+` | Either side is a string literal or statically `String` (including a String constant name) |
| `EQ_AOR_FORMAT_PERCENT` | `+`, `-`, `*` on a format-string `%` | Left operand is a string literal |
| `EQ_ROR_NULL_ORDER` | ordered variants of `==` / `!=` against `null` | Either side is `null` |
| `EQ_ROR_STRINGNAME_ORDER` | ordered variants, keeps the symmetric one | Either side is a StringName literal or statically `StringName` (variable, parameter, property, `Array[StringName]` element) |
| `EQ_ROR_OBJECT_ORDER` | ordered variants, keeps the symmetric one | Either side is provably an Object-derived type (an engine Object class or a project class registered with `class_name`); built-in value types and enums are never pruned |
| `EQ_ARITH_ZERO_ADD` / `EQ_ARITH_ZERO_SUB` | `n + 0 → −` and `n − 0 → +` | Both sides are integer literals |
| `EQ_ARMSWAP_SYMMETRIC` | swapping identical ternary arms | Both arms are byte-identical |
| `EQ_EMPTY_STRING_ORDER` | `== → <=` and `!= → >` against `""` | The other side is statically `String`; `== → >=` and `!= → <` are still generated |

Pruning happens after stable ids are assigned, so kept ids do not shift.

## Project entries: `.gqt-equivalents.json`

Register an acknowledged equivalent mutant at the project root, next to
`.gqt-scope.json`. gqt only reads this file, never rewrites it; it may be absent.
Only entries whose `match.file` names the file being run are evaluated (a
project-relative path, an absolute path, or the `res://` form all match).

```json
{
  "schema": "gqt-equivalents/1",
  "entries": [
    {
      "match": {"file": "systems/item/item_container.gd", "scope_id": "func:_stack_takes", "scope_hash": "<from the stub>", "site_index": 2, "line": 450, "column": 13, "kind": "ROR", "operator": "==", "original": "==", "mutated": "!="},
      "category": "data_convention",
      "reason": "the call convention makes the ordered variant unreachable",
      "premise": "callers keep the two items non-null and distinct",
      "guard_tests": ["res://tests/unit/container/test_grid_container_items.gd::test_can_place_item_at"],
      "registered_by": "<name>",
      "date": "2026-12-17",
      "review_status": "pending"
    }
  ]
}
```

- `match` comes verbatim from `summary.registration_stubs[]`: `file`,
  `scope_id`, `scope_hash`, `site_index`, `line`, `column`, `kind`, `operator`,
  `original`, `mutated`. The stub exists only for sites that actually executed,
  so a survivor always has one. Dry-run emits no stubs, and reused, equivalent,
  `load_time`, uncovered and budget-truncated sites have none either. Other
  keys next to the required fields (such as review notes) are allowed: they are
  not validated, not matched and not reported.
- `category` is one of `language_semantics`, `value_range`, `data_convention`,
  `static_undecidable`. `data_convention` requires non-empty `guard_tests`, each
  written as `script::test` (`res://tests/.../file.gd::test_name` or a
  project-relative script path).
- `reason`, `premise`, `registered_by` and `date` must be non-empty strings;
  `review_status` is one of `pending`, `accepted`, `rejected`. A `rejected`
  entry never takes effect and is reported as `review_status_rejected`;
  `pending` and `accepted` take effect.
- Malformed JSON, a wrong schema, or a missing required field fails the whole
  run by name and executes zero sites: `summary.error` starts with
  `equivalence ledger invalid — zero sites executed`.

## Effectiveness and invalidation

An entry takes effect only when all of these hold, and is then listed per site
in `summary.equivalent_registered` and `site_decisions` as
`equivalent(project:…)`:

1. The site still matches. With `site_index`: `scope_id` + `site_index` + the
   content signature (column, kind, operator, original, mutated); `line` is
   display-only, so a pure line shift does not invalidate the entry. Older
   entries without `site_index` fall back to the six-field match including
   `line`, which a line shift does break. Changing only the site's own column,
   operator or text gives `site_not_found` in either form.
2. The current `scope_hash` equals the registered one, else `function_changed`.
   Editing any other line of the enclosing function invalidates the entry; take
   the stub from a new report and register again. Inserting or deleting lines
   elsewhere in the file does not invalidate.
3. For `data_convention`, each guard test exists and is green. Existence is the
   union of `arms.gut_full.test_to_files` and the keys of `test_verdicts`
   (skipping `gherkin://`), so a green guard with no attributed production file
   counts too; the red set comes from the map baseline snapshot's `red_pairs`.
   Failures are `guard_test_missing`, `guard_test_red`, or
   `guard_test_unverified` when no fresh verdict table can be obtained (a stale
   or missing map, or `GQT_MUTATION_BASELINE_SOURCE=cold`).

An ineffective entry is listed in `summary.equivalent_ineffective` with its
`why` (`site_not_found`, `function_changed`, `guard_test_missing`,
`guard_test_red`, `guard_test_unverified`, `review_status_rejected`), and the
site runs as a normal mutant.

## Output & exit codes

- `summary.equivalent_pruned = {enabled, rules, sites_before, sites_after,
  items, execution_cost_saved}` appears when a system entry hits; `rules` counts
  hits per entry id and `items[]` lists each pruned site with its `stable_id`,
  `rule` and `proof`. Dry-run does not emit this key — read
  `summary.site_decisions` there instead, and `summary.operator_type_filter`
  (serial and dry-run reports carry it, the parallel path carries it too).
- `summary.equivalent_registered` / `summary.equivalent_ineffective` are only
  present when there are rows. Equivalent sites are not executed and do not
  count into `mutants`, `killed`, `survived` or `kill_rate`.
- `summary.registration_stubs[]` is the paste source for `match` (see above).
- `summary.site_decisions` is a `{stable_id: trigger}` map on every run that
  plans sites, dry-run included; the `plan_only` dry-run form and a single-site
  `--mutation` run do not emit it. `equivalent(system:ENTRY)` and
  `equivalent(project:ENTRY)` are the two ledger triggers.
- exit `0` = pass; `1` = verdict fail / abort; `2` = argument error.

## Failure semantics

| Symptom | Cause | What to do |
|---|---|---|
| `equivalence ledger invalid — zero sites executed` | `.gqt-equivalents.json` is malformed, has the wrong schema, or an entry lacks a required field | Fix the file at the entry the error names (`.gqt-equivalents.json#entries[i]: <reason>`) |
| `--mutation targets an equivalent site (…)`: ok=false, message ends with `rerun with GQT_MUTATION_EQUIVALENCE=0 to force execution` | The addressed site is pruned by the ledger | Re-run with `GQT_MUTATION_EQUIVALENCE=0`, or address another site. Dry-run fails the same way |
| `equivalent_ineffective` with `function_changed` | The enclosing function changed, so its `scope_hash` does not match the registered one | Take the stub from a new report and register again |
| `equivalent_ineffective` with `site_not_found` | The site's column, operator or text changed, or the entry has no `site_index` and its line moved | Take the stub from a new report and register again |
| `equivalent_ineffective` with `guard_test_missing` | The guard identity is in neither `test_to_files` nor `test_verdicts` | Point `guard_tests` at an existing `script::test`, or fix the map (`gqt measure map-update --project-root .`) |
| `equivalent_ineffective` with `guard_test_red` | The guard is red in the map baseline | Make the guard green, or remove the entry |
| `equivalent_ineffective` with `guard_test_unverified` | No fresh verdict table (stale or missing map, or `GQT_MUTATION_BASELINE_SOURCE=cold`) | Renew the map, or keep the default map baseline |
| `equivalent_ineffective` with `review_status_rejected` | The entry was rejected in review | Delete the entry or flip `review_status` to `pending`/`accepted` |

## Boundaries

- gqt never writes `.gqt-equivalents.json`; keep it in git and review it like
  source. Only entries for the file being run are evaluated.
- A total switch `GQT_MUTATION_EQUIVALENCE` defaults on; `0`, `false` or `no`
  disables both entry kinds for an audit. Unrecognized values warn once on
  stderr and behave as on. The old `GQT_MUTATION_EQUIV_PRUNE` variable is not
  read. `--mutate-all` disables differential reuse only, not the ledger.
- Version bumps (`OPS_VERSION`, currently `see1756/7`; certificates
  `killer-cert/5`) make the first run after the change a full rerun. When an
  older-key ledger exists for the same file, stderr discloses it once
  (`ledger for <rel> exists under a previous key (<key>) — identity or key
  changed, this run reruns the whole file (one-time invalidation)`); otherwise
  the first run simply shows `no_prior_manifest` for every site and `resumed: 0`.
  Switch versions only between two Harden rounds; the reuse side is in
  [mutation-verdicts.md](mutation-verdicts.md).
- System entries are code, so new rules ship with gqt and come with a pinned
  unit test in `tests/unit/test_see1756_system_entries.py` and, where relevant,
  `tests/unit/test_see1717_operator_and_lane.py`.
- `# gqt: no-mutate` changes product code; prefer a project entry for a single
  equivalent mutant.

## Command reference

Aligned with the `--help` output of gqt 0.4.5. The ledger adds no CLI flag;
its only switch is the environment variable `GQT_MUTATION_EQUIVALENCE`.
