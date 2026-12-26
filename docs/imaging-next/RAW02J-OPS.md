# RAW02J-D Operations and Scope Evidence (R1/R2)

## Scope and current status

- Phase-1 static/precheck revision only. Generation is **not released** in this round;
  no candidate or LUT was generated, trialed or tuned.
- The base is the **product original H table**; RAW02I is evaluated as an old
  counterexample. The report distinguishes the retained hypothetical I-incremental
  hitting-set diagnostic from the actual original-table support set.
- The actual support set is the **26-vertex full-prefix revision**. The earlier 24-vertex
  set was a historical single-peak precheck; C showed its nonlinear capacity was
  insufficient, so it is not used and this work does not revert to the old single-peak
  version. The support was not expanded to gather color samples.
- Inputs are public repository tables/evidence and the public synthetic grid only. No
  private images, original experiment directories, original logs, GPU, product path or
  system path were used. Dynamic work ran only through the installed experiment gate with
  temporary files in the task's dedicated output directory outside the repository. This
  document contains no machine-local paths or gate run identifiers.

## Minimal interface and reproducible commands

Exclusive files in `engine/tests/imaging_next/raw02j/`:

- `raw02j_scope.py`: entry evidence load audits public H LUT, reconstructed I, synthetic
  grid, constants and precision exceptions; `scope_report()` is the retained historical
  I-349 residual diagnostic; structural helpers `weights_at`, `nonzero_vertices`,
  `active_for_interval`, `boundary_info`; non-overwriting `write_json_new`.
- `raw02j_constraints.py`: support/catalog/color/budget helpers; `constraint_catalog`,
  `color_region_evidence`, `solve_budget`, `validate_support`; CLI non-overwriting.
- `raw02j_joint.py`: `joint_analysis(sample_step=2)` for identity audit, original-table
  vs I full-domain evidence, 26-vertex support, conservative G2 near-neutral enumeration,
  all offset lines, prefix-max falls, actual trajectories as self-check, interfaces,
  actual-vs-linear precheck, color gate, hard conflicts and budget; CLI non-overwriting.
- `raw02j_tables.py`: `export_tables(sample_step=2)` and `write_csvs(csv_dir)` for
  CSV-ready per-item mappings; CLI refuses an existing output directory.
- Tests: `test_raw02j_scope.py`, `test_raw02j_scope_constraints.py`,
  `test_raw02j_scope_joint.py`, `test_raw02j_scope_tables.py`.

Reproducible commands (run as serial test jobs under the installed experiment gate):

```text
python -B engine/tests/imaging_next/raw02j/raw02j_joint.py --out <new-joint.json> --sample-step 2
python -B engine/tests/imaging_next/raw02j/raw02j_tables.py --csv-dir <new-csv-dir> --sample-step 2
python -B -m unittest discover -s engine/tests/imaging_next/raw02j -p "test_raw02j_scope*.py" -v
```

CLI output paths must not already exist; existing files/directories are refused rather
than overwritten.

## Identity, constants and precision-exception audit (entry check)

`load_evidence()` performs `identity_audit` on entry and every entry point uses it:

- Full H table SHA-256 equals `RAW02H-ID.json` `file_sha256` and `RAW02I-RESULT.json`
  `source`/`restored`:
  `b62650ec01430f17755467b602f6cf10fb887666dbf358f386e7586bb2225d26`.
- Reconstructed I table SHA-256 equals `RAW02I-RESULT.json` `derived`:
  `cbdb6deef658429c298300ad568cf0901ef1df1438f65e602989e13872e2b478`.
- Header 28 bytes unchanged, length 3,295,528 bytes (65^3 little-endian FP32), finite
  densities in [0,5], 34 changed vertices, 87 incident cells, max density change
  `0.2132568359375`, I faces 192 shared / 102 exterior with gap 0.
- Constants match `RAW02H-ID.json` and `RAW02I-RESULT.json`; synthetic grid pin matches
  `RAW02I-RESULT.json` `inputs`.
- H precision exceptions preserved: `l/gray_-8` 7 q failures and strict paper blocks
  `k/gray_-8`, `l/gray_-8`, `l/gray_-7`, `l/gray_-5`; I prior extra 65 q failures kept
  separate; I candidate GPU not measured.
- I frozen 48 includes **5 diagonal vertices**; the 34 changed vertices are all
  non-diagonal. I actual mutable vertices = 34 non-diagonal; frozen non-diagonal = 43
  (34 changed + 9 unchanged); diagonal vertices were frozen by I.

## Support sets: actual 26-vertex original-table set vs legacy diagnostic

### Actual original-table support set (proposed)

Capacity-minimal support from the **original-table full-prefix failure rows** under the
first-order `|delta| <= 0.45` capacity criterion (26 vertices, 78 CMY variables; every
vertex has a capacity deletion witness; structural set 11 vertices with private
witnesses; packing lower bound **10**; not claimed globally optimal):

`(1,0,0),(1,1,0),(1,1,1),(1,1,2),(1,2,2),(2,1,2),(2,2,1),(2,2,2),(3,1,1),(3,3,3),(3,3,4),(3,4,3),(3,4,4),(4,3,3),(4,4,4),(5,3,3),(5,4,3),(5,5,5),(5,5,6),(5,6,5),(5,6,6),(6,6,6),(7,7,7),(7,8,7),(7,8,8),(8,8,8)`

- Structural size 11, packing lower bound 10, capacity_ok **10955/10955**, rank **78**
  full column rank, closed affected cells **101**, support outermost vertex 8 and
  affected-cell outermost vertex 9 (`<=12`).
- The 8 diagonal vertices are `(1,1,1),(2,2,2),(3,3,3),(4,4,4),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`
  (including `(4,4,4)`); 18 vertices are non-diagonal. I froze all diagonal vertices, so
  relaxing that extra freeze within G2 is required.
- Boundary metadata for the 101 closed affected cells: 201 shared face pairs and 175
  exterior faces, 81 points per face; old baseline density gap 0.

### Historical I-incremental diagnostic (retained)

The earlier 12-vertex set computed only from the I residual 349 rows is retained as a
historical diagnostic, not the actual original-table support:

`(1,1,1),(1,2,1),(1,2,2),(2,1,0),(2,3,3),(3,3,2),(4,3,2),(5,4,3),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`

- Its 349 rows used legacy fixed distinct-peak fall pairs (4 index, 26 offset), not the
  full-prefix constraint set. If inheriting I, the mutable domain must merge the 34
  previously changed I vertices: 12 incremental vertices union 34 I-changed vertices =
  **39 vertices**.
- Original-table support coverage of the legacy I-349 diagnostic: structural 347/349,
  capacity 342/349 (two unreachable offset step rows; 7 capacity-fail rows listed in
  JSON). Full prefix-max I failure rows (728): structural 726/728, capacity 720/728.
  Classification: old-fail persistent 601 (structural 601, capacity 597), I-new-only
  regression protection 127 (structural 125, capacity 123; the 7 I-introduced
  near-neutral cells). Regression rows are included as protection constraints in the
  full joint precheck.

## Original-table and old-I full-domain mapping

### Actual filtered counts (not nominal)

- 15 curves: equal-log 449 points, equal-index 449, 10 offset lines actual filtered
  total **2193 points** (2183 steps + 2183 prefix-fall checks; not nominal 2240), and 3
  actual trajectories of 4097 points each (self-check). Total curve points 15382, steps
  15367, prefix-fall sample checks 15367.
- Conservative near-neutral G2 enumeration: all **85** cells with grid-index range `<=1`
  in outer-limit cell indices 0..12, **27 points each = 2295 points**; all 442
  range-`<=1` cells in the volume are evaluated to report out-of-G2 baseline failures.
- Gray steps 12 rows; full conservative rows = **33041** (including 24576 trajectory
  self-check rows; formal G3 rows excluding trajectory self-check = **8465**), plus one
  G4 dark-contrast protection row = 33042 full joint rows.
- Historical nominal 2240 offset points / old 3970-row figures are placeholders only,
  not actual acceptance counts; actual filtered counts above are used.

### Gray steps (prior.patch_report 36-point replay dY)

- G3 gray step values use `prior.patch_report` 36-point replay `old_y`/`new_y`; for
  example I new `l` first step is `4.572793841362e-7` (about `4.573e-7`). Trace-q median
  gradients are retained for first-order precheck only and are clearly marked
  approximate (`gray_gradient_approx = true`).
- Old H failed steps: `r` step 2, `k` step 1, `l` step 2; old k dark-contrast middle
  `-2.386e-4 < 1e-4`. I new failed step: only `l` step 0; I dark contrast passes
  (`4.740e-4`).

### Failure rows, prefix-max falls and trajectories

- Prefix-maximum fall is checked at every sample: H old **7551** violating samples; I new
  **254**. Per curve old/new violating samples: equal 223/0, index 207/55, 10 offset
  lines 1224/199, trajectories 2009+2269+1619 = 5897/0.
- H old joint failure rows = **10955**: 3 gray steps + 1 dark-contrast + 2832 failed
  steps + 7551 prefix-fall samples + 568 G2 near-neutral points.
- I new joint failure rows = **728**: 1 gray step + 137 failed steps + 254 prefix-fall
  samples + 336 G2 near-neutral points.
- Exact existing-table feasibility: H old **false**; I new **false**. New-candidate
  actual feasibility is unknown (no candidate generated).
- Extra actual trajectories are self-check only; they are not formal G3 acceptance rows.
  All 3 fail on H old (steps 680/815/815; max fall ~1.01e-3) and pass on I new (falls
  <=4.191e-9). They are diagnostic recovery-coordinate medians with 1024 inserted
  segments, not extra capture data.
- Each curve max-fall summary and each prefix-fall row is a fixed-original-peak
  first-order snapshot; solver iterations must refresh prefix peaks. C's
  `raw02j_review.py` separately exports per-point prefix-peak full constraints; D's
  snapshot is not a replacement for that review.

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
  complete 27-point count 1539; old failures 568, I new failures 336; newly affected old
  failures 155, I new failures 155.

### Neighbour interfaces and splice counterexample

- I's own 87 cells: 192 shared + 102 exterior faces, 81 points/face, gap 0.
- Original support cells: 201 shared + 175 exterior faces, 81 points/face, old baseline
  gap 0. I evaluated on the original-support affected cells shows exterior gap `0.2063`:
  this is a **splice counterexample** (I changes spliced onto original-support
  boundaries), not a real discontinuity of I itself. I's own seams remain gap 0.

## Bounded precheck: linear relaxation vs true feasibility

- Capacity full rank is **not** joint feasibility; the 12-vertex I diagnostic does not
  represent solving from the original table.
- Signed-margin fix: `full_linear_precheck` keeps the original signed `need` (positive =
  violation, negative = slack); it no longer clips `b` to zero. Zero-gradient positive
  rows block feasibility and can never return feasible; negative slack is preserved.
- Original-support first-order relaxation: 78 variables, 10955 failed rows,
  capacity_ok 10955, rank 78; bounded projection did not converge within 800 iterations
  (max normalized violation 0.5549).
- Full joint linear rows for original support: **33042** rows (33041 full + 1 dark
  contrast; 10955 old-failing, 22087 old-passing; 15367 prefix-fall rows; 0
  zero-gradient-positive rows; formal G3 rows excluding trajectory self-check 8465,
  trajectory self-check rows 24576); bounded projection did not converge within 300
  iterations (max normalized violation 0.5776). It includes signed margins and fixed
  original-peak snapshots; it does not include all G4/G5, and is neither necessary nor
  sufficient for true nonlinear/G4/G5 feasibility. Solver iterations must refresh prefix
  peaks.
- I-incremental legacy diagnostic: 36 variables, 349 rows, capacity 349, rank 36;
  bounded projection and Hildreth did not converge.
- These are first-order snapshots only, not proofs of infeasibility or true feasibility.

## G4 color rules, optical reference boundary and blocking gate

G4 color thresholds are preserved unchanged: dark gray D50 Lab `C*<=2.2`, `DeltaE76<=2.5`;
changed vertices original `C*>=1.5` mean retention `>=80%`; original `C*>=3` pointwise
retention `>=60%`, hue `<=20 deg`; density change `<=0.45`.

- Color evidence is reported on the 101 closed original-support affected cells at
  `sample_step=2` (2727 samples); support is not expanded to manufacture samples.
  Max density change `0.2133` (0 failures); original `C*>=1.5` count 1650, mean retention
  `0.9557`, min `0.4076`, 125 below 0.80, 55 below 0.60, 33 hue shifts >20 deg;
  near-neutral new `C*` max `1.4997` passes 2.2, `DeltaE76` max `2.674` with 6 above
  2.5; original `C*>=3` count **0** (max old `C*=2.2366`).
- Because `C*>=3` sample count is zero, **key high-chroma protection evidence is missing
  and candidate release is logically blocked** (`high_chroma_protection_missing = true`,
  `blocks_candidate_release = true`). No candidate may be generated while this is missing.
- Optical reference boundary: only existing synthetic chart optical Y is used where
  present; no optical reference is fabricated for uniform fields or arbitrary affected
  points (`optical_reference_used = false`).

## Hard conflicts and limitations

1. **G4 high-chroma protection missing** (`blocks_candidate=true`): zero `C*>=3` samples
   in the affected region; candidate release blocked; no scope expansion for samples.
2. **Diagonal freeze conflict** (`blocks_candidate=true`): the 26-vertex support includes
   8 diagonal vertices `(1,1,1)..(8,8,8)` including `(4,4,4)`; I froze all diagonal
   vertices. Coordinator must authorize relaxing that extra freeze within G2.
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
- Rows: 33041 full conservative rows (8465 formal G3 excluding trajectory self-check +
  24576 trajectory self-check) + 1 dark-contrast protection row; 10955 original-table
  failing rows monitored; 15367 prefix-fall sample checks (refresh prefix peaks every
  iteration); conservative near-neutral 85 cells / 2295 points; 101 interface cells;
  2727 color samples at `sample_step=2`.
- Proposed solver: CPU-only two-stage trust-region SQP/interior-point with analytic
  trilinear/scan gradient and active-set reduction.
- Budget: `<=60` outer iterations, `<=180` Jacobian evaluations, `<=600` function
  evaluations, `<=300 s` CPU, no GPU. Stop rule: close unchanged if frozen gates fail
  after budget; no second candidate/tuning.

## Verification

- All 24 tests pass under the installed experiment gate; negative tests cover
  signed-margin preservation, zero-gradient positive infeasibility, tampered identity
  rejection, CLI non-overwriting and splice-counterexample labelling.
- CLI exports: joint JSON; CSV export produces `RAW02J-original_failures.csv` (10955
  rows), `RAW02J-i_failures.csv` (728), `RAW02J-i_legacy_349_diagnostic.csv` (349),
  `RAW02J-support_vertices.csv` (26), `RAW02J-support_affected_cells.csv` (101),
  `RAW02J-near_cells.csv` (442), `RAW02J-curves.csv` (15),
  `RAW02J-prefix_fall_violations.csv` (7805), `RAW02J-interfaces.csv` (1128),
  `RAW02J-identity_audit.csv` (29).
- No GPU, no candidate/LUT generation, no other session's outputs, no push.
