# measure — measurement chain (suite / scope / run / diagnose / map-update)

## When to use

- Build a reproducible **measurement suite definition** (which GUT face and
  which acceptance features participate in measurement).
- Run coverage measurement over the full GUT face and the gherkin suite,
  yielding per-function line coverage and CRAP data. Both arms run by default
  and their line sets are unioned into the same report;
  `GQT_MEASUREMENT_GHERKIN_DISABLED=1` pauses the gherkin arm. With
  `--test-attribution`, the run also records per-test/per-script covered lines
  as the primary attribution facts.
- Print the project's scope resolution — which files count as production,
  non-production, tests, and non-tests under the `.gqt-scope.json` rules
  (`measure scope`, read-only, no GUT).
- Diagnose per-feature acceptance timing.
- Refresh the project's single test-attribution map (`test-attribution/7`),
  the line-primary fact store behind mutation verdicts, selection and the
  Coverage Store projection. `measure map-update` creates, increments, or
  fully rebuilds it, or reports that it is already fresh.

## Plan-first flow

`gqt measure run` follows the same `plan → prepare → run` shape as
`gqt mutation`:

1. **plan** — recipe build, target universe enumeration, exclusion
   validation. Output is the in-memory suite, no execution. At run time,
   `--exclude gut_dir` is applied by one consumer-side filter to both the lazy
   baseline face and the instrumented GUT shards; recipe JSON and
   `recipe_hash` stay unchanged, and the two faces stay symmetric.
2. **prepare** — attribution instrumentation of the target tree, attribution
   map build/refresh, warm pool provisioning. Stage
   timings are disclosed on the report as
   `stage_timings.{instrument_prepare, baseline_preflight, gut_full_arm,
   gherkin_arm, planning, total}` (seconds, summed across the matching
   stage if it fires more than once). Each stage carries its own wall clock;
   a missing stage means it did not run.
3. **run** — the active instrumented arm or arms consume the prepared map.
   The report is written only after every named failure has been classified.

**No front-loaded baseline** (SEE-1631 §SPEC-019): the instrumented
`gut_full` arm runs directly — no uninstrumented baseline GUT precedes it, so
`stage_timings.baseline_preflight` is `0.0`. When the arm observes failing
`(script, test)` pairs, one same-face uninstrumented baseline is acquired
lazily and only the failures that are **new** against it gate the arm:

- pre-existing red tests are **absorbed**: they are excluded by name and
  disclosed on the map as `arms_state.gut_full.partial=true` plus
  `excluded_tests=[…]`; `baseline_failures_meta` carries `method` / `lazy` /
  `face` / `pairs` / `count` / `sha256` / `wall_s` / `status` /
  `excluded_tests` (`method="uninstrumented_run"`, `lazy=true`,
  `status="partial"`), and the run continues. Print lines:
  `measure: lazy baseline ABSORBED N pre-existing failing pair(s) EXCLUDED by
  name (top-1: <script>::<test>); baseline marked partial` and
  `measure: lazy baseline N failing pairs acquired uninstrumented (<s>s) —
  only NEW failures gate the arm`. A green arm pays no extra GUT.
- `GQT_MEASUREMENT_FAIL_ON_RED_BASELINE=1` (or any non-empty / non-`0` /
  non-`false` value) does not stop the arms: after an automatic map build it
  refuses to install a map that carries red evidence, failing loud with
  `fail_on_red_baseline: refusing to install auto-built attribution map —
  red evidence: [...]` (exit `1`, no map installed). Its effective scope is
  that install check only (the create / full-rebuild leg of the automatic
  map build; red evidence = an invalid arm, a partial arm, or a partial
  baseline). The arm execution of `measure run`, incremental renewals and
  the full rebuild taken inside an increment leg never read this switch:
  pre-existing failures are still absorbed by name and marked `partial`, and
  the map is installed as usual.

**Both arms run by default** (SEE-1631: atomization is complete, so the
SEE-1615 pause is no longer the default). Set
`GQT_MEASUREMENT_GHERKIN_DISABLED=1` (or any value other than `""`, `0`,
`false`) to pause the gherkin arm explicitly, with or without
`--test-attribution`: the arm entry has `state=disabled`,
`stage_timings.gherkin_arm` is `0.0`, and both `summary.gherkin_arm` and
`report.gherkin_arm` carry
`"disabled_pending_atomization — restored after SEE-1619 (shared-process
shards); env override GQT_MEASUREMENT_GHERKIN_DISABLED=0"`.

While paused, an ordinary run without `--test-attribution` uses single-arm
exit semantics: a valid, passing `gut_full` arm returns `ok=true` / exit `0`
with `certification=uncertified` and
`exit_semantics=single_arm_usable_gherkin_paused`; an invalid or failing
arm returns `ok=false` / exit `1`. Attribution runs retain their
`attribution_usable` semantics, and a dual-arm run keeps the union
semantics. Any presence of the retired `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` —
including `""`, whitespace, `0`, or `false` — is a named error, never a silent
alias.

**Roots resolve against the process CWD**: the positional roots of
`measure run` and `measure diagnose` are ordinary paths, globbed relative to
the directory the process runs in; they are not re-anchored to
`--project-root`. The examples above work because they run from the project
root. From another directory, pass absolute paths. A relative root that does
not exist under the CWD fails with `no .gd targets under roots`, and one that
resolves outside the project is rejected by name with
`target outside project root: <path> (root=<project root>)` — neither widens
the target universe to the project root. Anchoring a relative path to
`--project-root` applies to the target files of `mutation` and
`measure coverage` / `measure risk`; the `measure: targets_root_fallback`
disclosure belongs to mutation's git-diff target scoping (see
mutation.md), not to `measure run`.

## Prerequisites

- `.gutconfig.json` and `addons/gqt_gherkin/features/*.feature` exist (suite); GUT
  plus a Godot binary for `run` / `diagnose` / `map-update`. `measure suite`
  also requires the strict-root `harness.gd` and a nonempty addon
  `.gd`/`.feature` source set for its adapter fingerprint.
- Measurement artifacts are exploratory / diagnostic-only (`not_certified`),
  not a certification gate or CI KPI.

## Typical examples

```bash
# 1) Build the suite definition (read-only, measurement-suite/3;
#    default output ./recipe.json)
gqt measure suite --project-root . --out recipe.json
# Exclusions require a reason (an empty reason is an invalid recipe)
gqt measure suite --project-root . --out recipe.json \
  --exclude 'gherkin_feature:some_feature:reason here'

# 2) Measurement report (both arms by default)
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json

# Common increments: parallel shards / stability baseline / evidence bundles
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json \
  --shard-width 6 --stability-baseline previous-report.json --evidence-dir coverage-evidence

# Produce the line-primary attribution map (the truth source behind mutation).
# The same measured line facts later project mutation's Coverage Store without
# another instrumentation or GUT pass. The artifact lands next to the report
# as <out>.attribution.json; its path is disclosed as summary.attribution_map.
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json \
  --test-attribution

# 3) Per-feature timing diagnostics
gqt measure diagnose autoload systems --project-root . --recipe recipe.json \
  --features feature_a,feature_b --out diagnose.json

# 4) Refresh the project's unique attribution map. No map paths are passed:
# the map lives at .qa-cache/attribution-map.json and the tool decides whether
# to create, increment, or fully rebuild it (or reports it already fresh).
gqt measure map-update --project-root .

# Print the scope resolution the map universe is built over (read-only)
gqt measure scope --project-root .
```

## Output & exit codes

- `tool` is `measure.suite` / `measure.scope` / `measure.run` /
  `measure.diagnose` / `measure.map-update` respectively.
- suite: `measurement-suite/3`, with `gut_face`, `gherkin_face`,
  `toolchain`, `exclusions`, `recipe_hash` (identical content hashes
  identically across paths). `gherkin_face` requires `features`, `count`,
  `excluded`, `harness`, `adapter_source_sha256`, and `adapter_source_files`;
  `harness` requires `worker="generated/gherkin_worker.gd"`, `ops_version`, and
  `wiring_sha256`. The adapter fingerprint recursively covers addon `.gd`
  sources (no-follow; `.feature` content, `.uid`, README, and `.json` are
  excluded) — feature content is tracked by `gherkin_face.feature_sha256`
  instead, and `recipe_hash` excludes both that map and the feature list
  (`features` / `count`), so feature edits, additions, and removals renew the
  feature arm incrementally instead of invalidating the recipe.
  Legacy `/2`, `acceptance_face`, and `acceptance_feature` inputs fail loud;
  the exclusion scope is `gherkin_feature`.
- run: `measurement-report/3`, with `crap` records (see crap.md) and
  active-arm coverage data; a dual-arm run carries the two-arm
  coverage union. Every report remains
  `certification.status="not_certified"`, `evidence_level="exploratory"`,
  `diagnostic_only=true`.
- run: `summary.recovered_stale_backups` is the number of stale backup
  records that startup recovery restored before this run instrumented
  anything (`0` on a clean tree). `measure map-update`, `measure diagnose`,
  and the increment legs restore the tree the same way but carry no recovery
  count in their JSON.
- run exit semantics: `summary` adds `certification` (`certified` /
  `uncertified` / `unusable`), `union_certified`, `attribution_usable`,
  `exit_semantics` (`certified` / `artifacts_usable_union_uncertified` /
  `artifacts_usable_union_uncertified_dual_arm` /
  `single_arm_usable_gherkin_paused` / `failed`) and `attribution_map`
  when an attribution artifact exists. A fresh, execution-backed attribution
  map with an uncertified union exits **0** as
  `artifacts_usable_union_uncertified`. On an ordinary run without
  `--test-attribution`, both arms valid, a non-empty measurable subset whose
  files are all valid, and a non-empty `union.unmeasurable` list exits **0**
  with `certification=uncertified` and
  `exit_semantics=artifacts_usable_union_uncertified_dual_arm`; stderr lists
  each unmeasurable file as `measure: unmeasurable file <file>: <reason>`.
  This value is not reused for attribution runs or the paused single-arm path.
  With the gherkin arm paused (`GQT_MEASUREMENT_GHERKIN_DISABLED=1`), an ordinary
  run without attribution instead exits **0** when `gut_full` is valid,
  disclosed as `single_arm_usable_gherkin_paused`. Outside those usable
  forms, an invalid union or arm exits **1** with
  `reason="union invalid or arms invalid"`; a missing `union` block, an empty
  arms block, an invalid measurable subset, or an ordinary union failure with
  no unmeasurable files also stays `failed`. Stale map files alone do not make
  an attribution run usable.
- scope: `summary` carries `rules_file_present`, `rules_sha256`,
  `defaults_used`, `unconfigured_hint`, `counts` (per class: `production`,
  `non_production`, `test`, `non_test`), `universe_count`, `gd_count`, the four
  full class lists (`production`, `non_production`, `test`, `non_test`), plus
  `per_dir_counts`, `gut_dirs_effective`, `gut_dirs_excluded`,
  `features_excluded`, `excluded_production`, `excluded_production_stats`, and
  `excluded_reference_warnings`. Without `.gqt-scope.json` the generic default
  applies (`defaults_used=true`) and `unconfigured_hint` names it. Without
  `--project-root`, discovery walks up from the process CWD to the nearest
  `project.godot`; a project subdirectory therefore resolves to the project
  root rather than becoming the root itself. If no `project.godot` exists on
  that path, scope fails by name with exit `1`:
  `could not discover a Godot project root (no project.godot found walking up
  from: <start>); pass --project-root explicitly` — it never silently treats a
  non-project CWD as the root. An explicit root that does not exist keeps the
  named `project root not found` failure and its `summary.project_root` key.
  Every scope envelope carries `failures`: `[]` on success, the detail in
  `failures[0].reason` on failure (same text as `summary.error`).
- map-update: on success (`ok=true`, exit `0`) `summary.mode` is what the map's
  status predicted before the refresh — `create` / `increment` / `full` /
  `fresh` — with `map_path`, `already_fresh` and `fresh` alongside. `reason`
  appears only when this call involved a rebuild, and never on a `fresh`
  response: for a two-arm rebuild it is the structural or recipe-level factor
  text (e.g. `recipe: … recipe_hash_pristine stale vs current tree — rebuild
  the map`, or `report_recipe_hash: stored … != computed …` for toolchain
  drift) or the GUT-side fallback code recorded in the map ledger's
  `increment.reason` (`hash_mismatch_fallback`, `new_prod_file_fallback`,
  `calibration_due_fallback`, `rerun_surface_too_large_fallback`); when only
  the feature arm is rebuilt it is `gherkin_arm_full: <code>` (a missing
  feature fingerprint reports the `feature_sha256_missing: …` factor text).
  If this refresh produced a map whose feature arm is `invalid`
  (`arms_state.gherkin.state == invalid`), the command instead reports
  `ok=false` with exit `1` **while still installing the map**: `summary` adds
  `map_updated=true`, `invalid_arm="gherkin"`,
  `invalid_step=<arms_state.gherkin.invalid_reason>`, and `detail` (the map was
  updated and the GUT arm's results were kept). This is a fail-loud signal,
  not a crash (a failed feature leg and a project-owned validator check both
  land here): the map is fresh again, and the next feature-surface change that
  needs a rebuild restores the arm to `valid`. An `already_fresh` response keeps
  the old contract even when the map already carries an invalid feature arm.
  Other failures return `ok=false` with `summary.mode` plus `summary.error`
  (exit `1`) and leave the old map's bytes untouched — that includes the
  `error` mode predicted for unclassifiable changes.
- A call that actually renewed the map (any mode but `fresh`) also carries
  `summary.renewal_budget_s` and `summary.renewal_budget_source`
  (`parameter renew_budget_s=<s>`, `explicit env GQT_MAP_RENEW_BUDGET_S=<s>`,
  or `derived: max(60, 4×timeout_s=<s>)`); an `already_fresh` response keeps
  its key set unchanged. The renewal budget covers the preflight, every
  execution leg's clamped timeout, and the CPU/IO instrumentation-preparation
  stage: before preparing each target file, the stage checks the remaining
  budget and, once exhausted, returns `ok=false` / exit `1` without starting
  another file. A completed renewal is never turned into a failure.
- Three bounded-wait failures leave the old map's bytes untouched and return
  `ok=false` / exit `1`: the map lock was not obtained within its wait cap
  (`map lock wait exceeded <s>s on <lock file> — another renewal holds the
  lock …`); the renewal budget was already spent at entry (`renewal budget
  exceeded after stage 'preflight': budget=<s>s (source: …) — refusing to
  continue; old map bytes unchanged`); or instrumentation preparation exhausted
  it (`renewal budget exceeded during stage 'instrument prepare' (boundary:
  before next target file): budget=<s>s (source: …) — refusing to start the
  next target file's preparation; old map bytes unchanged`). Caps and overrides:
  [README.md](README.md) "Wait caps and `gate_wait_timeout`".
- The refreshed artifact is `test-attribution/7`. Its `test_verdicts` table
  holds one entry per test identity — green entries are `{"verdict": "green"}`,
  red entries are `{"verdict": "red", "classification":
  "pre_existing" | "suspected_intolerant" | "new", "script": …}` — and
  `identity_collisions` discloses, per `basename_key`, how a red key that
  arrived under a bare script basename or without a script was handled:
  `same_basename_resolved_by_path` (one of the `candidates` matched the full
  script path and became `resolved`), `same_basename_no_path_match` (no path
  match — every candidate is written red), or
  `empty_script_red_key_disclosed_not_emitted` (a bare test-name echo with an
  empty script is disclosed only and never enters the table). Test identities
  are full `res://` script paths
  (`res://tests/unit/affix/test_affix_factory.gd::test_q3…`), never bare
  basenames; Gherkin identities read
  `gherkin://feature/<feature key>::<compiled test name>`, where the second
  segment is the compiled test name (`_ident(scenario, index)` plus the
  zero-padded case ordinal) — not the scenario name.
- After a create, increment, or full refresh the map is current and usable, so
  `measure map-update`, `measure coverage`, `measure risk`, and `mutation`
  consume it directly. An increment ledger (`increment`) records `mode`,
  `reason`, `base_recipe_hash`, `changed_files` (all fifteen change classes,
  listed below), `rerun_scripts` / `dropped_scripts` / `rerun_sources`,
  `gherkin_rerun_features` / `gherkin_dropped_features`,
  `increments_since_full`, `calibration_policy`, `event_counts_stale`
  (the hit-event counters were not re-measured), `arm_exec_s`,
  `gherkin_leg_exec_s`, `rerun_executions`, `gherkin_leg_executions`,
  `rerun_execution_errors`, and — when an uninstrumented comparison ran —
  `gherkin_uninstrumented` / `gut_uninstrumented`. A normal increment has
  `mode="incremental"` with `reason=null` and bumps `increments_since_full` by
  one; an arm-level feature rebuild writes its own code into both
  (`gherkin_face_missing_fingerprint_full` /
  `gherkin_rerun_surface_too_large_fallback` /
  `gherkin_arm_not_inheritable_full`) and still bumps the counter by one; a
  GUT-side full-face fallback writes `mode="full"` and puts the fallback code
  only in `reason` (`hash_mismatch_fallback` / `new_prod_file_fallback` /
  `calibration_due_fallback` / `rerun_surface_too_large_fallback`), resetting
  the counter to zero (its ledger then carries only `mode` /
  `base_recipe_hash` / `changed_files` / `increments_since_full` / `reason`).
  `mode` therefore takes `incremental`, `full`, or one of the three
  arm-level codes — it is not yet a pure shape enum. The `increment` event
  that `gqt mutation` reports in `summary.attribution.events[]` follows the
  same contract: `mode` is the pipeline's return value and `reason` is
  present only when the pipeline produced one (a GUT-side fallback gives
  `mode="full"` plus its code); a normal increment has no `reason` key.
- The fifteen `changed_files` classes are `test_changed` / `test_new` /
  `test_removed` / `test_face_changed` / `prod_changed` / `prod_new` /
  `prod_removed` / `content_changed` / `content_new` / `content_removed` /
  `feature_changed` / `feature_new` / `feature_removed` / `untracked_removed` /
  `unknown`. Membership of the test lane is "scripts GUT actually executes"
  (gutconfig `dirs` × `prefix`; without a gutconfig the zero-config default is
  `tests/**/test_*.gd`). Helper, mock, probe, and CI scripts under `tests/`
  that GUT does not execute only refresh their `tests_face` binding on modify /
  add (`test_face_changed`, no rerun), and are purged by full path on delete
  (`test_removed`, no rerun). `prod_removed` also covers deleting a production
  `.gd` that has no baseline edges but is registered in `file_sha256`;
  deleting a path neither arm knows is the zero side-effect lane
  `untracked_removed` (nothing is rerun, removed, or reported), and truly
  unclassifiable changes abort by name instead of falling back.
- A Gherkin increment leg's execution account carries `rc`, `shard`,
  `executed_scripts`, `failing_tests`, `failing_scenarios`, `out` and `error`.
  When the leg ran and has red scenarios, verdicts are written back per identity
  from `failing_tests`, which lives in the same namespace as the identity's
  second segment (compiled test names): a scenario that ran and failed stays
  red, one that passed goes green, new feature identities are added to the
  table, and the baseline classification is carried over. `failing_scenarios`
  holds scenario names and is execution-account disclosure only — it is never
  compared against identities. When no failing name can be attributed
  (`failing_tests` absent or empty), every identity of that feature key is
  written red. A leg that itself fails (preflight / compile / adapter /
  `SuiteError` family) is a different shape: the feature arm becomes
  `state=invalid` with a named reason (nine-key `arms_state.gherkin`), its edges
  and `gherkin://` verdict rows stay out of the artifact, the GUT arm is
  inherited untouched, the map returns to fresh, and the ledger still records
  the planned rerun / dropped keys (`gherkin_leg_executions` is empty).
  `map-update` reports that invalid arm as a failure (above).
- Feature changes follow decision 20: editing or adding a feature reruns just
  that feature (`feature_sha256: changed=[…]` / `new=[…]`, `would_refresh` is
  `increment`); deleting one only purges its scenario identities and edges with
  no engine process (`removed=[…]`, also an increment). A feature-side full
  rebuild never rebuilds the GUT arm: rerun surface above the 0.05 ratio cap
  (`gherkin_arm_full: gherkin_rerun_surface_too_large_fallback`), a missing
  `feature_sha256` key, a feature-scope view defect, or a non-inheritable
  feature arm with a non-empty rerun surface
  (`gherkin_arm_full: gherkin_arm_not_inheritable_full`). All of these predict
  `would_refresh` = `full` with zero GUT processes. Only GUT-side or recipe-level
  factors rebuild both arms (toolchain drift is included directly), and the
  periodic calibration stays two-armed. Note that the cap is relative: on small
  projects (fewer than 20 known features) any single-feature change already
  exceeds 5% and takes the arm-level full rebuild.
- Uninstrumented comparisons: after an increment leg observes a red scenario or
  a newly red GUT test, the affected feature keys (resp. GUT scripts) run once
  more **without** instrumentation. A green comparison marks those rows
  `suspected_intolerant` instead of a real regression and contributes rows to
  the top-level `suspected_intolerance_draft`; a red comparison keeps the
  baseline classification (`new` when the baseline was green); no comparison
  evidence keeps the row red and discloses `no_evidence`. GUT comparisons only
  cover `res://` scripts in this round's GUT rerun surface, and a comparison
  counts as green only if that script actually executed (`executed`) — a
  zero-execution `rc=0` keeps the row red and is disclosed as
  `no_execution_evidence`. Ledger shape: `gherkin_uninstrumented =
  {green, red, no_evidence, executions[{key, rc, pairs, error}]}`,
  `gut_uninstrumented = {<script>: {rc, failing, executed, error},
  suspected, no_execution_evidence}`. Draft rows use the canonical
  `gherkin://feature/<key>` script identity on the increment leg (full-map
  builds use the raw generated path or an empty script, and one red scenario
  can yield two rows there) — do not expect both paths to be row-identical.
  Comparison suites are created with an ownership marker and removed on both
  success and failure paths (zero `.gqt-run-*` residue), and each key's XDG
  scratch directory is deleted through the shared forced-removal ladder.
- exit `0` = complete execution (including a usable attribution map whose
  union is uncertified, the ordinary dual-arm
  `artifacts_usable_union_uncertified_dual_arm` form, or a valid ordinary
  GUT-only run while the gherkin arm is paused); `1` = verdict/validation
  failure; `2` = argument error. On diagnostic lanes `ok` only means the
  command completed; lane anomalies are data, not exit codes.

## Failure semantics

- Exclusion without a reason → invalid recipe (`ok=false`).
- `--exclude gut_dir` applies to the lazy baseline face and to every
  instrumented GUT shard. Matching strips `/` from both sides and compares the
  whole entry; excluded tests are absent from both faces, so a red test in an
  excluded directory cannot become `new_failures`. The recipe JSON and
  `recipe_hash` are unchanged. If exclusions remove every `gut_face.dirs`
  entry, `measure run` fails before any arm starts GUT, in serial and
  `--arms-parallel` modes alike: `ok=false`, exit `1`,
  `summary.measurement_error: true`, and
  `failures[0].reason = "measurement_error: gut_dir exclusions remove every
  gut_face dir — nothing left to run (face=[...], exclusions=[...]); adjust
  --exclude so at least one gut dir remains"`.
- **Output paths that cannot be written** are named failures, never a bare
  traceback or a silent skip: exit `1`, one `ok=false` JSON, the target path
  and the OS reason in the text, no traceback, and instrumentation restored
  as on any failure path. `measure suite --out` and `measure diagnose --out`
  write to the path as given — the parent directory is not created for you;
  `measure run --out` and `<--out>.attribution.json` keep creating parent
  directories, and a mkdir that fails is named the same way.
  - `measure suite --out` → `recipe write failed: <path>: <reason>`
    (`summary.error` equals `failures[0].reason`).
  - `measure run --out` → `measurement report write failed: <path>: <reason>`
    in the same flat shape.
  - `measure run`'s other five touchpoints are raised in the measurement
    domain and surface with `summary.measurement_error: true` and
    `failures[0].reason = "measurement_error: <text>"`: an `--evidence-dir`
    that cannot be created (before any measurement) → `evidence dir create
    failed: <dir>: <reason>`; its run record and bundles → `evidence record
    write failed: <dir>: <reason>`; `--shard-log-dir` logs → `shard log write
    failed: <log>: <reason>`; the retained sink copies under it
    (`<dir>/<arm>-sinks`) → `sink retention write failed: <dir>: <reason>`;
    the `--test-attribution` artifact (written after the whole measurement,
    before the report) → `attribution artifact write failed: <path>:
    <reason>`.
  - `measure diagnose --out` → progress file `diagnostic progress write
    failed: <path>: <reason>`, leg logs `diagnostic baseline log write
    failed: <path>: <reason>` / `diagnostic instrumented log write failed:
    <path>: <reason>`, final report `diagnostic report write failed: <path>:
    <reason>` (`summary.error` equals `failures[0].reason`).
- Union validity on a dual-arm run: both arms must share source
  sha256, probe manifest and recipe_hash, differ in `run_uuid`, both be valid,
  and have different arm names; any violation → `valid=false` and
  `union=null`, so that file gets no score.
- Coverage across active arms is a **line-set union, never an average**
  (`coverage = |C_gut ∪ C_acceptance| / total` when both arms are active).
- Incremental map rebuilds must pass a conservation check (dropped identities
  outside the declared rerun/delete surface are rejected); unstable lanes
  produce no scores.
- **Interrupted instrumentation** — a previous `measure run`, `measure
  diagnose`, or `map-update` was killed mid-instrumentation. Every entry
  that rewrites production files in place starts with recovery, then a
  residue guard:
  - *Recoverable*: a trusted backup record exists at
    `.qa-cache/gqt-canonical-backups-<uid>/<run_uuid>/started.json` → the
    originals are written back, the hook files it created are removed, the
    record is deleted, and the command continues as normal (`measure run`
    reports the count in `summary.recovered_stale_backups`). This works from
    any shell: the record lives in the project tree, not under the killed
    process's `TMPDIR` / `HOME` / `XDG_*`. Rerun the same command; do not
    delete that directory first — it is the only way back.
  - *Not recoverable*: residue is still present after recovery (no trusted
    record, e.g. it was deleted or the tree was edited by hand) →
    `ok=false`, exit `1`, one JSON, no traceback, nothing instrumented.
    `measure run` returns `summary.measurement_error: true` with
    `failures[0].reason = "measurement_error: instrumentation residue
    detected in the project tree — refusing to instrument on top of it …"`;
    `measure diagnose` reports the same text in `summary.error`; `map-update`
    reports it as `summary.error` behind one of three wrappers, chosen by the
    renewal step it had entered (the guard text itself is identical):
    - map build — the map is missing or cannot be loaded:
      `prepare renewal failed (map build): attribution_generate_failed: …`
    - increment pipeline — every other staleness, including the GUT-side
      fallback full face: `renewal pipeline failed (MeasurementError): …`.
      This is not the `prepare renewal failed (increment)` shape, which is
      reserved for `IncrementError`.
    - structural full rebuild — a structure- or recipe-level change, such as
      an edited `.gqt-scope.json` or a different Godot version:
      `prepare renewal failed (rebuild): attribution_generate_failed: …`
    On all three `summary.mode` is present (`create`, `increment` or `full`,
    and `full`), the old map's bytes are unchanged, and stderr carries at most
    the usual named progress lines — never a traceback. The text ends with the
    startup recovery count and the affected files (project-root-relative).
    Restore the listed files (for example `git checkout -- <file>`), remove
    leftover hook files, then rerun.
  - *Backup root not trusted*: `.qa-cache` is a symlink, the backup root
    resolves outside the project, or it is not private to your uid (owner
    mismatch, or group/other permission bits) → named failure with the same
    shapes. gqt never falls back to another location.
  The guard scans the production face plus every file this call is about to
  rewrite (for `measure run` that is all `.gd` under the roots, regardless of
  scope rules), the root-tree hook files (`addons/gqt_cov_flusher.gd`,
  `gqt_cov_pre_hook.gd`, `gqt_cov_ctx.gd` as applicable per entry), and —
  for `measure diagnose` — a leftover flusher autoload in `project.godot`.
  It runs before any instrumentation face is built, so a residue tree fails
  fast instead of spinning.
- **Renewal failure shapes** (map contract `refresh`; `map-update` and the
  automatic preparation of `mutation` / `measure coverage` / `measure risk`
  share them):
  - *Unclassifiable change*: `status` predicts `would_refresh="error"` with the
    `increment_not_eligible: …` factor, and every entry fails with `ok=false` /
    exit `1` (`refresh refused (unclassifiable changed paths, §SPEC-046d): …`)
    without starting any renewal or test-execution engine process. The map's
    bytes are unchanged. Scope or classify the path, then rerun.
  - *A GUT rerun script that did not run*: the whole renewal is voided
    (`prepare renewal failed (increment): gut rerun script did not run
    (arm=gut_full) — incremental renewal voided (§SPEC-047: not-run is not
    red): script=… shape=… detail=…`), `ok=false` /
    exit `1`, map bytes unchanged, and no verdict row is added or rewritten for
    it. Shapes are launch failure / missing rc (`launch_or_rc_missing`),
    non-zero rc with no parsable failing names
    (`rc_nonzero_no_failing_names`), and rc `0` with zero execution evidence
    (`zero_execution_evidence`). Real GUT 9.6 reports a parse error
    (`Failed to load script … Parse error`) as the third shape — engine rc `0`
    with nothing executed — not the second; the semantics are the same: "did not
    run" is not "ran and failed". Fix the script and the next command redoes
    the renewal on its own. A rerun that ran and failed still records red per
    name with the baseline classification carried over.
  - *A rerun script that times out*: excluded by name instead of failing —
    `arms_state.gut_full.excluded_tests=[…]` plus `partial=true`, its previous
    line facts and verdicts are inherited unchanged, and the command succeeds.
    `increment.rerun_execution_errors` lists such accounts as execution
    evidence only, never as verdict semantics.
  - *Recipe not buildable* (config face deleted/corrupted, or zero `.feature`
    files left on disk): `status` predicts `full`, but the renewal fails by
    name in the rebuild stage — `prepare renewal failed (rebuild):
    attribution_generate_failed: recipe unavailable: …` (for example
    `addons/gqt_gherkin/features has no .feature files`) — and the old map's
    bytes are unchanged, so it stays stale until the recipe builds again.
- Attribution usability requires real execution evidence: no bundle, zero tests,
  or zero probes without `vacuous` is invalid. A legitimate empty face remains
  usable when probes fired or the measured surface is genuinely vacuous. An
  invalid map fails loud; the next preparation renews it instead of consuming
  a false empty truth.
- **Empty test face / zero execution evidence**: each `gut_full` arm discloses
  `collected_scripts` and `execution_stream`. Zero collected scripts →
  `invalid_reason=empty_test_face`; scripts were collected but no GUT test
  stream was observed → `invalid_reason=no_execution_evidence`. Both are
  invalid arms and cannot take the paused single-arm exit-`0` path.
- **Arm `invalid_reason` classification** (execution/failure classes use
  priority order `launch_failure > shard_timeout > unattributed_failures >
  new_failures > reconciliation_failed`; an invalid arm carries the first
  matching class and the corresponding `invalid_evidence` block):
  - `launch_failure` — the Godot subprocess never reached GUT (looked like a
    binary / project-load failure). Evidence: `launch_failures=[shard ids]`.
  - `shard_timeout` — a shard exceeded its wall-clock budget. Evidence:
    `shard_timeouts=[shard ids]`.
  - `unattributed_failures` — failing tests whose `(script, test)` identity
    could not be attributed to a recorded baseline pair. Evidence:
    `unattributed=[(script, test), ...]` (top-N of total).
  - `new_failures` — failing tests not present in the baseline and not routed
    to suspected instrumentation intolerance. Evidence:
    `new_failures=[(script, test), ...]`.
  - `reconciliation_failed` — the run produced verdicts but the reconciliation
    pass disagreed (e.g. reported ok vs. observed line coverage diverged).
    Evidence: `reconciliation_failed=true`.
  The evidence block is disclosure-only and never overrides the priority
  ordering. An invalid arm never contributes to the union and is not scored.
- **Failure identity normalization**: an attributed `(script, test)` pair and
  its bare-name echo count once in baseline counts and disclosures; the
  attributed form is retained. Same-named tests in different scripts remain
  distinct identities.
- **Lazy baseline absorption disclosure**: when lazy acquisition absorbs one or
  more pre-existing red pairs, `baseline_failures_meta` carries
  `status=partial` plus the named `excluded_tests`, and stderr discloses
  `EXCLUDED by name`, matching the preflight path. Zero absorbed pairs do not
  add a partial marker.
- **Suspected instrumentation intolerance**: on the attribution auto-build
  path, an instrumented failure that passed on the uninstrumented baseline
  interrupts with `suspected_instrumentation_intolerance` and a ready-to-save
  `--intolerant-tests` draft. On the `measure run` lazy-baseline path, those
  proven pairs move out of `new_failures` into
  `instrumentation_intolerant.observed`, with `suspected_draft` in the report
  and the same classification/draft on stderr, so they do not invalidate the
  arm. Lazy acquisition failure has no such proof and stays fail-loud with an
  invalid arm; acceptance-arm failures remain visible and never enter this
  lane. Save the draft and pass it via `--intolerant-tests <path>` (or
  `GQT_MEASUREMENT_INTOLERANT_TESTS=<path>` for auto-build) to declare the
  tests as coverage blind spots. The increment legs use the same idea in a
  lighter shape: instead of interrupting anything, those rows stay red as
  `classification=suspected_intolerant` and the map's top-level
  `suspected_intolerance_draft` carries the draft rows (see Output & exit
  codes), one key shared by both legs.
- **Intolerant declaration schema and entry validation**: the document is a
  JSON object with optional `tests[]`, `coverage_limitations[]`, and
  `gherkin_scenarios[]`. A `tests[]` row requires non-empty `name` and
  `reason`; `script` may be omitted, but when present (including explicit
  null) it must be a non-empty string. A `coverage_limitations[]` row requires
  non-empty `file` and `reason`. A `gherkin_scenarios[]` entry requires
  non-empty `feature`, `scenario`, and `reason`, with optional `scenario_line`
  and `example_row_line`. The retired `acceptance_scenarios` key fails loudly
  instead of being ignored. The same loader as `mutation --intolerant-tests`
  validates the file at entry: an unreadable or non-JSON file gives
  `intolerant-tests load failed: <reason>`; a non-object document, non-list
  arrays, or invalid rows give `intolerant-tests malformed: <reason>`. Both
  return one `ok=false` JSON with exit `1` and no traceback, before
  instrumentation. The interruption draft
  `{"tests":[{"script":...,"name":...,"reason":...}], "coverage_limitations":[]}`
  is accepted by this loader unchanged after being saved.

## Boundaries

- `measure run` temporarily instruments the target tree and restores it
  atomically in `finally`; no residue on production trees. The same corridor
  covers every path that rewrites production files in place: the measurement
  arms (`measure run` and map builds), the instrumented leg of
  `measure diagnose`, and the gut / gherkin increment legs of `map-update`.
  Before the first write each path drops a backup record at
  `.qa-cache/gqt-canonical-backups-<uid>/<run_uuid>/started.json` holding
  the original text of every file it is about to rewrite plus the list of
  hook files it will create; it is deleted on success and is what the next
  call restores from if the process is killed.
- The Gherkin arm uses the same addon preflight as `gherkin run`:
  `compile_preflight` and per-key replay run before one `validator.gd` launch,
  which in turn precedes shared GUT fan-out. A failed validator marks the arm
  invalid and leaves no tool-owned private-suite residue. This addon handshake
  is distinct from the uninstrumented `baseline_preflight` described above.
- The acceptance arm runs **shared shards** (SEE-1619): features are grouped
  into private suites so several keys share one GUT process, with real fan-out
  `len(groups) × reps` instead of one process per feature per rep. A feature
  only falls back to a singleton process when it fails shared validation this
  run; such downgrades are disclosed by name in `process_fallbacks:[{key,reason}]`
  (sorted by key, present on every return path, empty when fully atomic), never
  packaged as valid when both shared and isolated runs are red, and their
  concurrency is still capped by `--gherkin-shards`. Only tool-owned private
  suites are deleted; caller-owned directories are preserved. Cleanup failure
  marks the arm invalid and discloses the residue path.
- The W4 probe (default `aidomain_integration`) records measured wall clock
  into `performance.gherkin_probe`; `measure risk --performance-file`
  accepts externally fed measurements (validated before any measurement
  lane — see crap.md).
- One map per project, at `.qa-cache/attribution-map.json`. Its location is
  decided by code: no flag or environment variable points the tool at another
  file, and the retired spellings `--attribution-map`, `--no-attribution-auto`,
  `--test-attribution-out`, the `map-update` positional roots, and its
  `--recipe` / `--baseline` / `--changed` / `--out` / `--calibration-every` /
  `--attribution-causal` arguments are argparse usage errors (exit `2`, no
  stdout JSON). `mutation`, `measure coverage`, `measure risk`, and `measure
  map-update` renew the map during preparation and only read it while running.
- The map's status is a read-only probe inside the tool (zero renewal, zero
  GUT, zero import, zero writes), not a CLI command. It returns `present`,
  `fresh`, `factors`, `would_refresh`, `scope`, `reason`, and `last_cost`
  (plus `view` when fresh, and `error` / `missing` when the map is absent),
  and `would_refresh` always equals what the refresh then does (`create` /
  `increment` / `full` / `error`). Every stale factor is named by prefix —
  `schema:`, `arms:`, `recipe:`, `tests_face:`, `content:`, `test_verdicts:`,
  `feature_sha256:`, `feature_sha256_missing:`, `report_recipe_hash:`,
  `view:`, `increment_not_eligible:` — plus the GUT-side fallback codes
  (`fallback: new_prod_file_fallback`, `calibration_due_fallback`,
  `rerun_surface_too_large_fallback`, `hash_mismatch_fallback`) and the
  arm-level flag `gherkin_arm_full: <code>` (which means only the feature arm
  is rebuilt and the GUT arm never spawns a process). `reason` is taken from
  the same plan object rather than parsed out of the factor strings. Users
  meet these through `mutation --dry-run`: the
  `attribution_map_missing_or_stale` plan problem carries them as
  `evidence.reason`, with `evidence.would_refresh` and `evidence.last_cost`.
- `GQT_ATTRIBUTION_MAP_MODE=off` is the diagnostic switch that suppresses
  automatic map renewal: an existing fresh map is still consumed, but a
  missing map is a named error (`no_attribution_map`, or
  `prepare renewal produced no map at the default path` from
  `measure map-update`) instead of being built.
- Scope rules live in `<root>/.gqt-scope.json`. `production.include` is a
  whitelist of `{kind: dir|file|ext, value}` entries; `production.exclude` is
  a blacklist whose every entry carries a `reason`; the test whitelist is read
  from `.gutconfig.json` and the gherkin features directory, never configured
  twice. `tests.exclude` (`dir` or `feature` kinds, each with a `reason`)
  really removes those tests from the face — `measure scope` reports them under
  `gut_dirs_excluded` / `features_excluded` and lists the files as `non_test`.
  An absent rules file is legal: the generic default applies (everything
  non-hidden is production; gutconfig dirs and features are tests) and
  `measure scope` says so in `unconfigured_hint`. A misspelled path, an empty
  whitelist, an exclude without a reason, or an unreadable file is a named
  failure (exit `1`). The rules file is bound into the recipe, so changing it
  makes the map stale (`recipe:` plus `report_recipe_hash:` factors, full
  rebuild). The map universe is the full set these rules resolve.
- The `/7` attribution map stores `test_to_lines`, `script_to_lines`,
  `line_to_tests`, and the instrumentable line surface. File/function views are
  derived from those lines plus the source registry, not independently measured.
- Mutation projects the scripts in its actual `tests_glob` into a
  `see1420-coverage/2` entry from the same `/7` facts. A persisted projection —
  bound to the current map's content and execution evidence (SEE-1594 A05) —
  or a fresh map can serve the prefilter without another instrumentation pass;
  binding drift invalidates the projection and is disclosed.
- The manual `see1420-coverage/1` store is retired (SEE-1594 A04): mutation
  prefilter no longer reads it, and no writer produces it. Leftover `/1`
  files on disk are rejected by schema. Coverage answers come from the
  line-level map (single source of truth).
- Schema upgrades are fail-loud: an old-schema or otherwise unusable map is
  judged not fresh and rebuilt by the next preparation. An **unreadable** map
  (bad JSON, an old schema, a parse failure) is rebuilt atomically as
  `create`, with no `.bad-*` backup left behind; if the rebuild itself fails,
  the command fails by name and the old file's bytes stay untouched.
- The internal `DEFAULT_RERUN_FULL_FACE_RATIO` is `0.05`: if the candidate
  rerun scripts exceed 5% of the baseline script face, the refresh falls back
  to a full rebuild, reported as `reason: rerun_surface_too_large_fallback`.
  This was calibrated on a warm KOL copy (824 files / 285
  scripts): incremental cost was approximately `16.16s + 8.878s × rerun
  scripts`, full-face cost was `223–227s`, and the crossover was about 23.6
  scripts (8.3%). The 5% cap estimates about 140.5s at the boundary, below the
  225.25s full-face midpoint and with noise-band headroom.
- The Gherkin leg has its own `0.05` cap: too many features to rerun rebuilds
  **only the feature arm** (`gherkin_arm_full:
  gherkin_rerun_surface_too_large_fallback`, GUT arm untouched), and a two-armed
  full calibration rebuild is due once `increments_since_full` reaches 5
  (`calibration_due_fallback`).
- Each arm carries `unattributed_files`: production files with unattributed
  hits, for which test-window attribution is lossy. Incremental artifacts carry
  the union of the baseline list and this round's changed/new production files.
  This is measurement-completeness disclosure only: mutation's strict per-test
  filter does not consume the list or widen selection to function/file faces.

## Acceptance performance harness (SEE-1619)

`tests/integration/run_see1619_gherkin_perf.py` compares the **shared-shard
and per-feature process shapes within the same gqt branch** (not a cross-version
master comparison) on the same KOL input, reps, concurrency and an isolated
store, never extrapolating wall clock from process counts:

```bash
GQT_MEASUREMENT_GHERKIN_DISABLED=0 PYTHONPATH=src python3 -I tests/integration/run_see1619_gherkin_perf.py \
  --project-root <kol-copy> --godot "$GODOT" --aa 3 --rounds 3 \
  --report <work>/acceptance-perf.json
```

The environment prefix keeps the Gherkin arm on explicitly (`0` means the
same as the default, which already runs both arms). Reports use
`doc="see1619-gherkin-perf/1"` and per-round
`gherkin_wall_s`; resume rejects the retired `see1619-acceptance-perf/1`
document instead of mixing old and new rounds.

- A/A noise samples come only from the independent shared-A block before the
  first B (`baseline_samples ≥ 3`); interleaved A/B pairs (`interleaved_pairs
  ≥ 3`) must follow that block, and starting interleaving with an insufficient
  baseline is a named batch failure.
- `speed_gate.ok` requires `median_ratio > threshold` **strictly** — equality
  is not a pass; reports carry absolute seconds, ratios and per-round
  process/shard accounts, and INCONCLUSIVE is never written as PASS.
- Batch rounds (`--mode A/B --round-index`) cannot bypass the merged summary:
  once `rounds_complete=true`, the exit code follows that summary (MEASURED →
  0, otherwise 1); incomplete reports resume under the same semantics.
- Disclosure limit (LOW D-A): the summary does not carry the underlying
  `rc/exit_semantics` or gut-arm health; a single round's `rc=1/ok=false` is
  uncertified-by-design, and MEASURED only proves acceptance-arm validity plus
  round completeness plus the speed gate.

## Command reference (aligned with the current `--help` output)

### measure suite

`gqt measure suite [--project-root <root>] [--out recipe.json] [--exclude scope:entry:reason ...]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | discover from CWD | Target Godot project root; explicit value wins and invalid values fail loud |
| `--out <path>` | `./recipe.json` | Recipe JSON output path; the parent directory must already exist — a failed write is a named failure |
| `--exclude <scope:entry:reason>` | repeatable | Exclude a GUT dir or gherkin feature; an empty reason fails loud. `gut_dir` exclusions are consumed by both the lazy baseline and the instrumented GUT shards at run time, without changing the recipe JSON or hash; removing the whole GUT face is a named failure before GUT |

### measure scope

`gqt measure scope [--project-root <root>]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | discover from CWD upward (nearest `project.godot`) | Target Godot project root; discovery failure fails loudly (`could not discover a Godot project root …; pass --project-root explicitly`). An explicit value that does not exist is a named failure (exit `1`) |

Read-only and zero-write: prints the four class lists and counts produced by
`.gqt-scope.json`, the per-directory counts, the excluded entries with their
reasons, and any reference warnings. Output keys are listed under
[Output & exit codes](#output--exit-codes).

### measure run

`gqt measure run <roots...> [--project-root <root>] --recipe <recipe.json> --out <report.json> [all options]`

Acceptance-specific repeat/shard/adaptive/parallel knobs apply only when the
gherkin arm runs (the default); with `GQT_MEASUREMENT_GHERKIN_DISABLED=1`
that arm stays disabled.
The retired `--acceptance-probe-keys`, `--acceptance-shards`,
`--acceptance-repeats`, and `--acceptance-adaptive` spellings are not aliases:
they are argparse usage errors (exit `2`, no stdout JSON).

| Argument | Default | Meaning |
|---|---|---|
| `<roots...>` (positional) | required | Target `.gd` roots (recursive glob); `gut_full` runs the full gutconfig face and the gherkin suite also runs, unless paused with `GQT_MEASUREMENT_GHERKIN_DISABLED=1` |
| `--project-root <root>` | discover from roots/CWD | Project root containing `addons/gut` + `.gutconfig.json`; explicit value wins |
| `--recipe <path>` | required | `measurement-suite/3` JSON from `gqt measure suite` |
| `--out <path>` | required | `measurement-report/3` output JSON path (parent directories are created; a failed write is a named failure) |
| `--baseline-failures <path>` | omitted | JSON of pre-existing un-instrumented failing `(script, test)` pairs; new failing pairs gate the arm; bare names are rejected as ambiguous |
|  |  | Without it, the gut_full arm **lazily** acquires the baseline only when the instrumented arm observed failures (one same-face uninstrumented GUT run; green arms pay zero extra GUT); acquisition failure is fail-loud and the arm stays invalid. With `--test-attribution`, the emitted attribution map records a `baseline_failures_meta` disclosure key (`method` / `face` / `count` / `sha256` / `wall_s`) describing how that baseline was acquired; the key is carried across `measure map-update` increments and is disclosure-only (consumers do not read it). The acceptance arm is never baselined — its failures stay visible |
| `--intolerant-tests <path>` | omitted | JSON declaring instrumentation-intolerant tests and coverage limitations; declared tests bypass failure gating by name and are disclosed as coverage blind spots. Validated at entry with the same loader as `mutation`; malformed input fails before instrumentation. Auto-build interruptions provide a ready-to-save object-form draft (`tests[]` + `coverage_limitations[]`) that this loader accepts unchanged. Also readable from `GQT_MEASUREMENT_INTOLERANT_TESTS` |
| `--gherkin-probe-keys [keys]` | `aidomain_integration` | W4 gherkin cost-probe keys |
| `--timeout <s>` | 180 | GUT timeout seconds per arm (must be ≥1); zero or negative values are usage errors: exit `2`, readable stderr, no stdout JSON |
| `--stability-baseline <path>` | omitted | Prior measurement report; fids whose covered lines differ route to the unstable lane (no score) |
| `--shard-width <n>` | 6 | gut_full parallel shard count (1 = sequential) |
| `--gherkin-repeats <n>` | 3 | Repetition cap for the gherkin arm, used only together with `--gherkin-adaptive` (floor 1); without it the arm runs one round per shard group |
| `--gherkin-shards <n>` | 4 | Acceptance parallel shard count |
| `--shard-log-dir <dir>` | omitted | Retain per-shard full logs and raw sink copies; a dir that cannot be written fails the run by name |
| `--evidence-dir <dir>` | omitted | Per-arm `coverage-evidence/2` bundle + run record output dir; a dir that cannot be created or written fails the run by name |
| `--test-attribution` | off | Emit a line-primary `test-attribution/7` artifact with per-test/per-script covered lines, reverse lookup, derived file/function views, a `test_verdicts` table, `identity_collisions` disclosure and execution evidence. When off, no attribution artifact is written; while acceptance is paused the ordinary run uses the documented single-arm exit semantics. The artifact path is `<--out>.attribution.json`, decided by the tool and disclosed as `summary.attribution_map`; a failed artifact write fails the run by name |
| `--attribution-causal` | off | Also wrap `call_deferred/create_timer` creation sites so their callbacks are attributed to the creating test; requires `--test-attribution` |
| `--gherkin-adaptive` | off | Repeat gherkin rounds until two consecutive rounds add no new lines to the line-set union, capped at `--gherkin-repeats`; off = one round per shard group (the `gut_full` arm is always single-round) |
| `--arms-parallel` | off | Run gut_full and acceptance arms concurrently; the timing baseline must be redefined when enabled |
| `--godot-bin <path>` | omitted | Per-command Godot binary override |

### Watching progress (`measure run`)

`measure run` writes progress lines to **stderr** only (stdout stays exactly one
JSON object); they are disclosure-only and never affect arm validity or the
`ok` gate:

```text
measure: arm=gut_full start shards=6 reps=1
measure: arm=gut_full shard=3/6 rep=0/1 start
measure: arm=gut_full shard=3/6 done s=42.1
measure: arm=gut_full done state=valid wall_s=180.3
measure: arm=gherkin start shards=4 reps=1
measure: lazy baseline 2 failing pairs acquired uninstrumented (75.7s) — only NEW failures gate the arm
```

For per-shard raw GUT logs, pass `--shard-log-dir <dir>` and follow the files:
`tail -f <dir>/gut_full-shard<i>-rep<r>.log` (one file per shard/repetition).

### measure diagnose

`gqt measure diagnose <roots...> [--project-root <root>] --recipe <recipe.json> --features <k1,k2> --out <diagnose.json> [--timeout 480] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `<roots...>` (positional) | required | Directories whose `.gd` files are instrumented |
| `--project-root <root>` | discover from CWD | Target Godot project root; explicit value wins and invalid values fail loud |
| `--recipe <path>` | required | Measurement suite JSON (verify + feature lookup) |
| `--features <k1,k2>` | required | Comma-separated acceptance feature keys; recipe keys and requested keys (including `a+b` members) normalize non-`[A-Za-z0-9_]` characters to `_`, so `my-demo` and `my_demo` resolve identically |
| `--out <path>` | required | Diagnostic report JSON path (progress written after each feature); the parent directory must already exist — a failed write is a named failure |
| `--timeout <s>` | 480 | Per-leg GUT timeout seconds |
| `--godot-bin <path>` | omitted | Per-command Godot binary override |

### measure map-update

`gqt measure map-update [--project-root <root>] [--timeout 600] [--renew-budget N] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | discover from CWD | Target Godot project root; explicit value wins |
| `--timeout <s>` | 600 | Per-leg GUT timeout in seconds; also derives the total renewal budget when `--renew-budget` and `GQT_MAP_RENEW_BUDGET_S` are absent |
| `--renew-budget <s>` | derived: `max(60, 4×--timeout)` | Total renewal wall-clock budget in seconds. It is checked at preflight and before each target file's instrumentation preparation, and each execution leg's timeout is clamped to the remaining budget. Exhaustion returns a named `ok=false` / exit `1` without changing the old map's bytes; a completed renewal is not turned into a failure. This flag wins over `GQT_MAP_RENEW_BUDGET_S`; either beats the derived value |
| `--godot-bin <path>` | omitted | Godot binary for the toolchain probe |

A thin adapter over the map contract's refresh: one call creates, increments,
or fully rebuilds the project's unique map, or reports it already fresh. No
map paths are taken and no change list is supplied — the refresh derives the
invalidation surface from the map's own bindings (recipe and toolchain hash,
test face, production and feature content). The `summary` keys and the
increment ledger are described under [Output & exit codes](#output--exit-codes).
