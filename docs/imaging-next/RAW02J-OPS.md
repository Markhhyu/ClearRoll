# RAW02J-D Operations and Scope Evidence

## Scope and clarified phase boundary

- Worker D, task `task_feba9e64a843`, dispatch `ctx_50b259d7f7fc`.
- The base is the **product original H table**; RAW02I is evaluated as an old
  counterexample. The report explicitly distinguishes the hypothetical
  **I-incremental hitting set** from the **original-table support set**.
- Phase 1 is static/precheck scope work only: no new candidate was generated or trialed.
  Generator work waits for C written release. The support set was not expanded to gather
  color samples; the coordinator checks color and in-region high-chroma coverage
  separately.
- Inputs are public repository tables/evidence only: H LUT, `RAW02H-CONSTANTS.csv`,
  `RAW02H-ID.json`, `RAW02I.md`, `RAW02I-OPS.md`, `RAW02I-RESULT.json`, RAW02I CSVs,
  raw02i tools and the public synthetic grid. H file identity was not re-established.
  Old/new tables were reconstructed in memory from the public H LUT plus
  `RAW02I-VERTICES.csv`. No private images, original experiment directories, original
  logs, GPU, product path or system path were used. Dynamic work ran only through the
  installed gate (`run_4c3bf7b875aa-J-D-*`, `--kind test`) with temporary files inside the
  D output directory (`%LOCALAPPDATA%/CR-RAW02J-80D7/D`).

## Minimal interface

Exclusive files in `engine/tests/imaging_next/raw02j/`:

- `raw02j_joint.py`
  - `joint_analysis(sample_step=2)`: original-table full-domain failures, actual support
    vs I-incremental set, expanded near-neutral cells, all 10 offset lines, peak falls,
    actual trajectories, interfaces, actual-vs-linear precheck, color region, budget.
  - Helpers: `evaluate_curves()`, `curve_failure_items()`, `gray_report()`,
    `near_all_report()`, `interface_report()`, `full_linear_precheck()`.
  - CLI: `python -B raw02j_joint.py --out <joint.json> [--sample-step 2]`.
- `raw02j_scope.py`
  - `load_evidence()`, `scope_report()`, `weights_at()`, `nonzero_vertices()`,
    `active_for_interval()`, `boundary_info()`; CLI `--out`.
- `raw02j_constraints.py`
  - `structural_support()`, `capacity_support()`, `validate_support()`,
    `map_against_support()`, `build_linear_system()`, `optical_reference()`,
    `constraint_catalog()`, `color_region_evidence()`, `solve_budget()`,
    `classification_summary()`, `analyze()`; CLI `--out`.
- Tests: `test_raw02j_scope.py`, `test_raw02j_scope_constraints.py`,
  `test_raw02j_scope_joint.py`.

## Actual original-table support set (proposed)

Capacity-minimal support from the **original-table failure rows** under the first-order
`|delta| <= 0.45` capacity criterion (24 vertices, 72 CMY variables; inclusion-minimal
with a capacity deletion witness for every kept vertex; not claimed globally optimal):

`(1,0,0),(1,1,0),(1,1,1),(1,1,2),(1,2,1),(1,2,2),(2,2,1),(3,2,2),(3,2,3),(3,3,2),(3,4,3),(3,4,4),(4,4,4),(5,3,3),(5,4,3),(5,5,5),(5,5,6),(5,6,5),(5,6,6),(6,6,6),(7,7,7),(7,8,7),(7,8,8),(8,8,8)`

- Structural greedy/pruned support: 11 vertices; pairwise-disjoint packing lower bound:
  **10**. The lower bound is not claimed tight.
- Original failure rows covered: `capacity_ok = 3419/3419`, rank `72` full column rank.
- Closed incident affected cells: **100**; support outermost vertex index 8 and
  affected-cell outermost vertex index 9, both `<= 12`; all incident cells of support
  vertices are included. Boundary metadata: 200 shared face pairs and 177 exterior faces
  in the closed affected set, 81 points per face, old baseline density gap 0.
- The set includes diagonal vertices `(1,1,1),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`, so the I
  diagonal-anchor freeze must be relaxed within G2 for the next phase.
- Deletion evidence: structural-private witnesses for the 11-vertex structural set and
  capacity-private witnesses for all 24 capacity vertices; one capacity expansion vertex
  was pruned. No global optimality claim.

### Distinguished hypothetical I-incremental hitting set

The earlier 12-vertex set computed only from I residual failures is kept separately as a
hypothetical incremental set (not the actual original-table support):

`(1,1,1),(1,2,1),(1,2,2),(2,1,0),(2,3,3),(3,3,2),(4,3,2),(5,4,3),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`

It has structural size 11, packing lower bound 8, 36 CMY variables, 349/349 capacity-ok
on I residual rows, rank 36. The original-table 24-vertex support structurally covers all
349 I residual rows but capacity-covers 348/349: the one failure is
`near/(1,2,2)/(0.75,0.75,0.75)`, an I-introduced row, not an original-table failure; it
does not block the original-table support selection.

## Original-table full-domain failures (H base; I as old counterexample)

Joint full-domain failure rows: **H old = 3419**, **I new = 482** (both tables fail exact
joint feasibility). Breakdown of H old rows: 3 gray steps + 1 G4 dark-contrast row +
2847 curve/trajectory rows + 568 near-neutral interior points.

### Gray steps and dark contrast

- Old H failed gray steps: `r` step 2 (-6 -> -5), `k` step 1 (-7 -> -6), `l` step 2
  (-6 -> -5); old k dark contrast middle `-2.386e-4 < 1e-4`.
- I new failed gray steps: only `l` step 0 (-8 -> -7) at `4.568e-7 < 1e-6`; I dark
  contrast passes (`k` middle `4.740e-4`).
- Old spans/middle: r 6.549e-4/2.014e-4, k 1.509e-3/-2.386e-4, l 3.200e-4/8.363e-5.
  I spans/middle: r 1.048e-3/2.423e-4, k 1.870e-3/4.740e-4, l 4.830e-4/1.129e-4.

### Profiles, all 10 offset lines, peak falls and actual trajectories

| curve group | old H failures | I new failures | notes |
| --- | --- | --- | --- |
| equal-log, 449 points | 71 steps + fall 1.003e-3 | passes (fall 7.604e-7) | recovered by I |
| equal-index, 449 points | 90 steps + fall 1.120e-3 | 36 steps + fall 2.091e-4 | partial |
| 10 near-neutral offset lines | all 10 fail steps and falls | 7 lines fail | all 10 checked full domain |
| 3 actual trajectories, 4097 points each | all 3 fail; steps 680/815/815, fall ~1.01e-3 | passes; falls <=4.191e-9 | r/k/l |

- Equal-index 4-8 detail: `4.59375 -> 5` fall `2.09098e-4`, worst step
  `4.96875 -> 5` `-3.10391e-5`; `5.6875 -> 6` fall `1.28217e-4`, worst step
  `5.96875 -> 6` `-2.54153e-5`; `6.75 -> 7` fall `8.24463e-5`; `7.8125 -> 8` fall
  `3.39905e-5`. I cells `(5,5,5)`, `(6,6,6)`, `(7,7,7)`, `(8,8,8)` were outside I's
  frozen support, so those index troughs were unreachable under I.
- Every curve records separate per-step rows and a peak-to-trough cumulative fall row
  (not only target gray pairs). The old H equal/index/offset/trajectory curves all fail
  both checks; I recovers 7 of 15 failing curves, leaving equal-index and 7 offset lines.
- Actual trajectories use each exposure's five dark-gray recovery-coordinate medians
  with 1,024 inserted segments per interval (3 x 4,097 points); they are diagnostic
  trajectories, not additional captured samples. Precheck thresholds are step `>= -1e-6`
  and fall `<= 2e-6`.

### Near-neutral complete points and expanded neighbour cells

- Evaluated all 442 grid cells with grid-index range `<= 1` over the volume:
  H old 603 failure points; I new 371.
- Within G2 allowed cell indices `0..12` (85 range-`<=1` cells): H old **568** failures;
  I new **336**.
  - H old inside I's 30 affected cells: 413 = 321 recovered by I + 92 persistent.
  - H old outside I's 30 cells but inside G2 scope: **155** failures in **17** cells
    (including cells `(4,4,5)` onward), newly affected when support expands.
  - I new in G2: 321 old-only recovered, 247 persistent (92 in I30 + 155 outside),
    89 I-new-only.
- Out-of-G2 baseline: **35** H old failures in **13** high-index cells (`58..63`) are
  outside G2 outer limit 12 and cannot be affected under G2. They are reported separately
  and are not part of G3 affected-cell scope.
- Original support affected near-neutral cells: **57** = I's 30 + **27 newly affected
  neighbour cells** (list in JSON). Complete points: 57 x 27 = **1539**. Old failures in
  affected cells 568; I new failures 336; old failures in newly affected cells 155; I new
  failures there 155.

### Neighbour-cell interfaces

- I's 87 incident cells: 192 shared faces + 102 exterior faces, 81 points per face,
  maximum density gap 0.
- Original support's 100 closed affected cells: 200 shared faces + 177 exterior faces,
  81 points per face, old baseline gap 0.
- I evaluated on the original-support affected cells shows an exterior-face gap of
  `0.2101`: I changed vertices outside the original support, demonstrating why the
  original-table support and closed affected-cell scope matter. A future candidate
  restricted to the original support preserves those exterior faces by construction.

## Bounded joint constraint precheck: linear relaxation vs true feasibility

- **Exact existing-table feasibility** (evaluated on the full joint domain above):
  H old **false** (gray 3, dark contrast fail, curve failure rows 30, near 568 in G2 +
  35 out-of-G2, trajectories 3); I new **false** (gray 1, dark contrast pass, curve rows
  16, near 336 in G2 + 35 out-of-G2, trajectories 0). New candidate exact feasibility is
  **unknown/not tested**: no candidate was generated in phase 1.
- **Bounded linear relaxation** (first-order necessary precheck only; not true
  feasibility):
  - Original support: 72 variables, 3419 failed rows, capacity-ok 3419, rank 72; bounded
    projection did not converge within 800 iterations (max normalized violation 0.652).
  - Full joint linear rows for original support: **16934** rows (12 gray + 1 dark
    contrast + equal 449 + index 449 + offset lines actual domain + trajectories
    3x4097 + 57x27 near; 3419 old-failing, 13515 old-passing; 0 zero-gradient-positive
    rows); bounded projection did not converge within 300 iterations (max violation
    0.786).
  - I-incremental set: 36 variables, 349 failed rows, capacity-ok 349, rank 36; bounded
    projection and Hildreth did not converge within fixed test sweeps.
- Linear relaxation failure to converge is unresolved numerical evidence, not a proof of
  infeasibility; no global feasibility or optimality claim is made.

## Color coverage (reported without expanding support)

On the original-support affected region (100 cells, `sample_step=2`, 2700 samples):
max density change `0.2133` (0 failures); old `C* >= 1.5` count 1584, mean retention
`0.9527`, minimum `0.4076`, 135 below 0.80, 60 below 0.60, 33 hue shifts above 20 deg;
near-neutral new `C*` max `1.4997` (passes <=2.2) but `DeltaE76` max `2.674` (6 above
2.5); old `C* >= 3` count **0** (max old `C* = 2.2366`), so high-chroma retention/hue
evidence is **N/A**. `optical_reference_used = false`; no optical reference was
fabricated. Support/affected cells were not expanded for color sampling.

## Solving budget for later generator

- Variables: 72 CMY density shifts (24 vertices x 3), bounds `|delta| <= 0.45` (common
  restricted mode: 24 variables).
- Constraints: 16,933 full-domain G3 rows plus 1 dark-contrast protection row; 3,419
  original-table failing rows monitored; 100 interface cells; 2,700 color samples at
  `sample_step=2`.
- Proposed solver: CPU-only two-stage trust-region SQP/interior-point with analytic
  trilinear/scan gradient and active-set reduction for color/interface rows.
- Budget: `<=60` outer iterations, `<=180` Jacobian evaluations, `<=600` function
  evaluations, `<=300 s` CPU, no GPU. Stop rule: close unchanged if frozen gates still
  fail after budget; no second candidate/tuning.

## Prechecks, counterexamples and dynamic runs

- `test_raw02j_scope.py`: reconstruction counts, I 89/92/321/308 decomposition, 4-8 index
  falls/steps, endpoint weights/nonzero sets, path-vs-endpoint active sets, boundaries,
  equal profile.
- `test_raw02j_scope_constraints.py`: I-incremental structural/capacity support
  lower bound and deletion witnesses, closure/outer limit, I-support unreachability/DOF
  mapping, full constraint catalog and H/I precision exceptions, optical no-fabrication,
  color N/A status, out-of-limit/duplicate/empty support counterexamples, analyze JSON.
- `test_raw02j_scope_joint.py`: original 24-vertex vs I-incremental 12-vertex distinction,
  structural size 11/packing lower bound 10/capacity 3419/rank 72, deletion witnesses,
  original support coverage of I residual (349 structural / 348 capacity with the
  I-introduced exception), H old 3419 vs I new 482 failure rows, all 10 offset lines,
  actual trajectories, peak falls, 568/155/35 near-neutral accounting and 27 newly
  affected cells, interfaces, actual-vs-linear separation, full 16,934-row linear
  precheck, color N/A, solver budget, JSON serialization.
- Gate test run `run_4c3bf7b875aa-J-D-28` (`--kind test --wait 1800`): 16 tests, OK,
  exit 0. CLI reports and dynamic exploration runs were serial gate tests `J-D-01`..
  `J-D-26`; no GPU, no candidate generation, no other session's outputs.
- Open items for coordinator: C written release still pending; proposed 24-vertex support
  includes diagonal vertices (relax I diagonal freeze within G2); not proven globally
  optimal (packing lower bound 10); nonlinear/actual new-support feasibility unknown;
  full joint linear relaxation unresolved; high-chroma `C* >= 3` affected-region evidence
  N/A; 35 pre-existing high-index near-neutral H failures (cells 58-63) are outside G2
  modification scope and reported separately; I-incremental capacity 348/349 on an
  I-introduced row; color coverage is reported without scope expansion.
