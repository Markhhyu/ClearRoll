# RAW02J-D Operations and Scope Evidence (R1)

## Scope and phase boundary

- Worker D, task `task_837cdc767498`, dispatch `ctx_1fc1ded14710`.
- R1 is a concentrated precheck revision; generation is **not released** in this round.
- The base is the **product original H table**; RAW02I is evaluated as an old
  counterexample. The report distinguishes the hypothetical **I-incremental hitting
  set** (retained diagnostic) from the **original-table support set** (actual proposal).
- No new candidate/LUT was generated or trialed. The support was not expanded to gather
  color samples. All inputs are public repository tables/evidence and the public
  synthetic grid; no private images, original experiment directories, original logs,
  GPU, product path or system path were used. Dynamic work ran only through the installed
  experiment gate with temporary files in the task's dedicated output directory outside
  the repository. This document intentionally contains no machine-local paths.

## Minimal interface and reproducible commands

Exclusive files in `engine/tests/imaging_next/raw02j/`:

- `raw02j_joint.py`
  - `joint_analysis(sample_step=2)`: identity audit, original-table vs I evidence,
    actual support vs I-incremental set, conservative G2 near-neutral enumeration,
    all offset lines, prefix-max falls, actual trajectories, interfaces,
    actual-vs-linear precheck, color gate, hard conflicts, solver budget.
  - `identity_audit(evidence)`, `evaluate_curves(evidence)`,
    `curve_failure_items(evidence, specs, tag)`, `gray_report(evidence)`,
    `near_all_report(evidence)`, `interface_report()`, `full_linear_precheck()`.
  - CLI: `python -B engine/tests/imaging_next/raw02j/raw02j_joint.py --out <joint.json> --sample-step 2`.
- `raw02j_tables.py`
  - `export_tables(sample_step=2)` returns CSV-ready rows for original failures, I
    failures, legacy I-349 diagnostic, support vertices, closed affected cells, near
    cells, curves, prefix-fall violations, interfaces and identity audit.
  - `write_csvs(csv_dir, sample_step=2)`; CLI:
    `python -B engine/tests/imaging_next/raw02j/raw02j_tables.py --csv-dir <csv-dir> --sample-step 2`.
- `raw02j_scope.py`: `load_evidence()`, `scope_report()` (historical I-349 residual
  diagnostic), structural helpers, `weights_at`, `boundary_info`; CLI `--out`.
- `raw02j_constraints.py`: support/catalog/color/budget helpers (`validate_support`,
  `constraint_catalog`, `color_region_evidence`, `solve_budget`, etc.).
- Tests: `test_raw02j_scope.py`, `test_raw02j_scope_constraints.py`,
  `test_raw02j_scope_joint.py`, `test_raw02j_scope_tables.py`.

Test command (run under the installed experiment gate as a serial `--kind test` job):

```text
python -B -m unittest discover -s engine/tests/imaging_next/raw02j -p "test_raw02j_scope*.py" -v
```

## Identity, constants and precision-exception audit

`identity_audit` verifies and records:

- Full H table SHA-256 equals `RAW02H-ID.json` `file_sha256` and `RAW02I-RESULT.json`
  `source`/`restored`: `b62650ec01430f17755467b602f6cf10fb887666dbf358f386e7586bb2225d26`.
- Reconstructed I table SHA-256 equals `RAW02I-RESULT.json` `derived`:
  `cbdb6deef658429c298300ad568cf0901ef1df1438f65e602989e13872e2b478`.
- 28-byte header unchanged, total length 3,295,528 bytes (65^3 little-endian FP32),
  finite densities in [0,5], 34 changed vertices, 87 incident cells, max density change
  `0.2132568359375`, I faces 192 shared / 102 exterior with density gap 0.
- Constants match `RAW02H-ID.json` and `RAW02I-RESULT.json`; synthetic grid pin matches
  `RAW02I-RESULT.json` `inputs`.
- H precision exceptions preserved: `l/gray_-8` 7 q failures and strict paper blocks
  `k/gray_-8`, `l/gray_-8`, `l/gray_-7`, `l/gray_-5`; I prior extra 65 q failures kept
  separate; I candidate GPU not measured.
- I frozen 48 includes **5 diagonal vertices**; the 34 changed vertices are all
  non-diagonal. Thus I actual mutable vertices = 34 non-diagonal; frozen non-diagonal =
  43 (34 changed + 9 unchanged); diagonal vertices were frozen by I.

## Support sets: actual original-table set vs I-incremental diagnostic

### Actual original-table support set (proposed)

Capacity-minimal support from the **original-table failure rows** under the first-order
`|delta| <= 0.45` capacity criterion (26 vertices, 78 CMY variables; every vertex has a
capacity deletion witness; structural set 11 vertices with private witnesses; packing
lower bound **10**; not claimed globally optimal):

`(1,0,0),(1,1,0),(1,1,1),(1,1,2),(1,2,2),(2,1,2),(2,2,1),(2,2,2),(3,1,1),(3,3,3),(3,3,4),(3,4,3),(3,4,4),(4,3,3),(4,4,4),(5,3,3),(5,4,3),(5,5,5),(5,5,6),(5,6,5),(5,6,6),(6,6,6),(7,7,7),(7,8,7),(7,8,8),(8,8,8)`

- Structural size 11, packing lower bound 10, capacity_ok **10955/10955**, rank **78**
  full column rank, closed affected cells **101**, outermost support vertex 8 and
  affected-cell vertex 9 (`<=12`). Support has 8 diagonal and 18 non-diagonal vertices;
  diagonal vertices require relaxing I's extra diagonal freeze within G2.
- Boundary metadata for the 101 closed affected cells: 201 shared face pairs and 175
  exterior faces, 81 points per face; old baseline density gap 0.

### Hypothetical I-incremental diagnostic (retained)

The earlier 12-vertex set computed only from the I residual 349 rows is retained as a
diagnostic, not the actual original-table support:

`(1,1,1),(1,2,1),(1,2,2),(2,1,0),(2,3,3),(3,3,2),(4,3,2),(5,4,3),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`

- Its 349 residual rows used legacy fixed distinct-peak fall pairs (4 index, 26 offset),
  which are not used for the actual full precheck.
- If inheriting I, the mutable domain must also merge the **34 previously changed I
  vertices**: 12 incremental vertices union 34 I-changed vertices = **39 vertices**.
- Original-table support coverage of the legacy I-349 diagnostic: structural 347/349,
  capacity 342/349 (unreachable: two offset step rows; 7 capacity-fail rows listed in
  JSON). Full prefix-max I failure rows (728) coverage: structural 726/728, capacity
  720/728. Classification: old-fail persistent 601 (structural 601, capacity 597),
  I-new-only regression protection 127 (structural 125, capacity 123; regression cells
  are the 7 I-introduced near-neutral cells). Regression rows are included as protection
  constraints in the full joint precheck.

## Original-table and old-I full-domain mapping

### Actual filtered counts (not nominal)

- 15 curves total: equal-log 449 points, equal-index 449, 10 offset lines actual filtered
  total **2193 points** (2183 steps + 2183 prefix-fall checks; not the nominal 2240), and
  3 actual trajectories of 4097 points each. Total curve points 15382, steps 15367,
  prefix-fall sample checks 15367.
- Conservative near-neutral G2 enumeration: all **85** cells with grid-index range `<=1`
  in outer-limit cell indices 0..12, **27 points each = 2295 points**; all 442 range-`<=1`
  cells in the volume are also evaluated to report out-of-G2 baseline failures.
- Gray steps 12 rows; full G3 conservative rows = **33041**; plus one G4 dark-contrast
  protection row = 33042 full joint rows.

### Failure rows and prefix-max falls

- Prefix-maximum fall is checked at **every sample**: H old has **7551** violating
  samples; I new has **254**. Per curve old/new violating samples: equal 223/0, index
  207/55, 10 offset lines 1224/199, trajectories 2009+2269+1619 = 5897/0.
- H old joint failure rows = **10955**: 3 gray steps + 1 dark-contrast + 2832 failed
  steps + 7551 prefix-fall samples + 568 G2 near-neutral points.
- I new joint failure rows = **728**: 1 gray step + 137 failed steps + 254 prefix-fall
  samples + 336 G2 near-neutral points.
- Exact existing-table feasibility: H old **false**; I new **false**. No candidate was
  generated, so actual new-support feasibility is unknown.
- Solver constraints must refresh prefix peaks during iterations; fixed 4/26 pairs from
  the I draft are not used as the constraint set.

### Gray, profiles, offsets, trajectories and peak falls

- Old H gray failed steps: `r` step 2, `k` step 1, `l` step 2; old k dark-contrast
  middle `-2.386e-4 < 1e-4`. I new failed gray step: only `l` step 0 at `4.568e-7`;
  I dark contrast passes (`4.740e-4`).
- Equal-log old 71 failed steps + max fall `1.003e-3`; I passes (fall `7.604e-7`).
- Equal-index old 90 failed steps + max fall `1.120e-3`; I 36 failed steps + max fall
  `2.091e-4` (4.59375->5 fall `2.09098e-4`, 5.6875->6 `1.28217e-4`, 6.75->7
  `8.24463e-5`, 7.8125->8 `3.39905e-5`).
- All 10 offset lines fail steps and falls on H old; I new still fails 7 lines.
- All 3 actual trajectories fail on H old (steps 680/815/815; max fall ~1.01e-3);
  I new passes all three (falls <=4.191e-9). Actual trajectories are diagnostic
  recovery-coordinate medians with 1024 inserted segments, not extra capture data.

### Near-neutral complete points and neighbour expansion

- All 442 range-`<=1` cells: H old 603 failures, I new 371.
- Conservative G2 scope (85 cells, 2295 points): H old **568**, I new **336**.
  - Inside I's 30 near cells: 413 old = 321 recovered by I + 92 persistent.
  - Outside I's 30 cells but in G2 scope: **155** old failures in **17** cells,
    including `(4,4,5)` onward; I new remains 155 there.
  - I-new-only in G2: 89 points in 7 cells (regression protection).
- Out-of-G2 baseline: 35 old failures in 13 high-index cells (`58..63`) cannot be
  affected under G2 outer limit 12; reported separately.
- Original support affected near cells: **57** = I's 30 + **27 newly affected** cells;
  complete 27-point count 1539; old failures 568, I new failures 336; newly affected
  old failures 155, I new failures 155.

### Neighbour interfaces

- I cells: 192 shared + 102 exterior faces, 81 points/face, gap 0.
- Original support cells: 201 shared + 175 exterior faces, 81 points/face, old baseline
  gap 0. I evaluated on the original-support affected cells shows exterior gap
  `0.2063` because I changed vertices outside the original support.

## Bounded precheck: linear relaxation vs true feasibility

- Capacity full rank is **not** joint feasibility; I's 12-vertex diagnostic does not
  represent solving from the original table.
- Original-support first-order relaxation: 78 variables, 10955 failed rows,
  capacity_ok 10955, rank 78; bounded projection did not converge within 800 iterations
  (max normalized violation 0.5549).
- Full joint linear rows for original support: **33042** rows (33041 G3 + 1 dark
  contrast; 10955 old-failing, 22087 old-passing; 15367 prefix-fall rows; 0
  zero-gradient-positive rows); bounded projection did not converge within 300 iterations
  (max normalized violation 0.5334). Prefix-fall rows are linearized at the current
  original-table prefix peaks and must be refreshed during solving.
- I-incremental legacy diagnostic: 36 variables, 349 rows, capacity 349, rank 36;
  bounded projection and Hildreth did not converge.
- These are necessary first-order prechecks only, not proofs of infeasibility or true
  nonlinear feasibility.

## G4 color rules and blocking gate

G4 color thresholds are preserved unchanged: dark gray D50 Lab `C*<=2.2`, `DeltaE76<=2.5`;
changed vertices original `C*>=1.5` mean retention `>=80%`; original `C*>=3` pointwise
retention `>=60%`, hue `<=20 deg`; density change `<=0.45`.

- Evaluated on the 101 closed original-support affected cells at `sample_step=2`
  (2727 samples, no support expansion): max density change `0.2133` (0 failures);
  original `C*>=1.5` count 1650, mean retention `0.9557`, min `0.4076`, 125 below 0.80,
  55 below 0.60, 33 hue shifts >20 deg; near-neutral new `C*` max `1.4997` passes 2.2,
  `DeltaE76` max `2.674` with 6 above 2.5; original `C*>=3` count **0** (max old
  `C*=2.2366`).
- Because the `C*>=3` sample count is zero, **key high-chroma protection evidence is
  missing and candidate release is logically blocked** (`high_chroma_protection_missing =
  true`, `blocks_candidate_release = true`). Support is not expanded to manufacture
  samples. `optical_reference_used = false`; no optical reference was fabricated.

## Hard conflicts and limitations

1. **G4 high-chroma protection missing** (`blocks_candidate=true`): zero `C*>=3` samples
   in the affected region; candidate release blocked; no scope expansion for samples.
2. **Diagonal freeze conflict** (`blocks_candidate=true`): the original support includes
   8 diagonal vertices; I froze all diagonal vertices. Coordinator must authorize
   relaxing that extra freeze within G2.
3. **Out-of-G2 high-index H failures** (`blocks_candidate=false`): 35 old near-neutral
   failures in cells `58..63` are outside G2 outer limit 12 and cannot be affected under
   G2; reported separately.
4. **Nonlinear joint feasibility unknown**: capacity full rank is not joint feasibility;
   bounded linear relaxation did not converge; no candidate was generated.
5. I-incremental inheritance requires merging 34 previously changed vertices (union 39);
   the 12-vertex set alone is not a valid original-table domain.

## Solver budget for later generator

- Variables: 78 CMY density shifts (26 vertices x 3), bounds `|delta| <= 0.45` (common
  restricted mode: 26 variables).
- Rows: 33041 full-domain G3 rows + 1 dark-contrast protection row; 10955 original-table
  failing rows monitored; 15367 prefix-fall sample checks (refresh prefix peaks every
  iteration); conservative near-neutral 85 cells / 2295 points; 101 interface cells;
  2727 color samples at `sample_step=2`.
- Proposed solver: CPU-only two-stage trust-region SQP/interior-point with analytic
  trilinear/scan gradient and active-set reduction.
- Budget: `<=60` outer iterations, `<=180` Jacobian evaluations, `<=600` function
  evaluations, `<=300 s` CPU, no GPU. Stop rule: close unchanged if frozen gates fail
  after budget; no second candidate/tuning.

## Verification

- Gate test run `run_4c3bf7b875aa-J-D-37` (`--kind test --wait 1800`): **22 tests OK,
  exit 0**.
- CLI runs under gate: `J-D-31`/`J-D-32` joint JSON; `J-D-35` CSV export. The CSV export
  produces `RAW02J-original_failures.csv` (10955 rows), `RAW02J-i_failures.csv` (728),
  `RAW02J-i_legacy_349_diagnostic.csv` (349), `RAW02J-support_vertices.csv` (26),
  `RAW02J-support_affected_cells.csv` (101), `RAW02J-near_cells.csv` (442),
  `RAW02J-curves.csv` (15), `RAW02J-prefix_fall_violations.csv` (7805),
  `RAW02J-interfaces.csv` (1128), `RAW02J-identity_audit.csv` (29).
- No GPU, no candidate/LUT generation, no other session's outputs, no push.
