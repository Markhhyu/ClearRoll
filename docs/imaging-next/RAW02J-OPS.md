# RAW02J-D Operations and Scope Evidence

## Scope and phase boundary

- Worker D, task `task_421c1f65ab8f`, dispatch `ctx_8a1a39eea700`.
- Phase 1 is scope, structural reachability, constraint design and static analysis only.
- No new candidate was generated or trialed; generator work waits for C written release.
- Inputs were the public repository tables and authorized RAW02I evidence: `RAW02I.md`,
  `RAW02I-OPS.md`, `RAW02I-RESULT.json`, `RAW02I-VERTICES.csv`, `RAW02I-CELLS.csv`,
  `RAW02I-PATCHES.csv`, the raw02i tools and public synthetic grid. The public H LUT and
  `RAW02H-CONSTANTS.csv`/`RAW02H-ID.json` supply the base table, constants and precision
  exceptions. H file identity was not re-established here.
- Old and new tables were reconstructed from the public H LUT plus the published
  `RAW02I-VERTICES.csv` old/new vertex bytes; no private images, original experiment
  directories, original logs, GPU, product path or system path were used. Dynamic work ran
  only through the installed gate (`run_4c3bf7b875aa-J-D-*`, `--kind test`) with temporary
  files inside the D output directory (`%LOCALAPPDATA%/CR-RAW02J-80D7/D`). No other
  session's outputs were reused.

## Minimal interface

Exclusive files in `engine/tests/imaging_next/raw02j/`:

- `raw02j_scope.py`
  - `load_evidence()`: reconstructs old/new volumes, 34 changed vertices, 87 incident
    cells and public constants/grids; does not redo H identity.
  - `scope_report()`: full failure mapping with direction, start/end 8 vertices and
    trilinear weights, nonzero endpoints, shared/exterior boundary, and I-support
    reachability.
  - `weights_at()`, `nonzero_vertices()`, `active_for_interval()`, `boundary_info()`:
    reusable structural helpers.
  - CLI: `python -B raw02j_scope.py --out <scope.json>`.
- `raw02j_constraints.py`
  - `structural_support()`, `capacity_support()`, `validate_support()`,
    `map_against_support()`, `build_linear_system()`, `optical_reference()`,
    `constraint_catalog()`, `color_region_evidence()`, `solve_budget()`,
    `classification_summary()`, `analyze(sample_step=8)`.
  - CLI: `python -B raw02j_constraints.py --out <constraints.json> [--sample-step 8]`.
- Tests: `test_raw02j_scope.py`, `test_raw02j_scope_constraints.py`.

## RAW02I failure decomposition (G3 full domain)

Reconstructed counts match the published RAW02I evidence: 34 changed vertices, 87 incident
cells, 30 near-neutral bases and 810 near-neutral checks:

| near-neutral class | count |
| --- | ---: |
| introduced | 89 |
| persistent | 92 |
| resolved | 321 |
| pass | 308 |

The 89 introduced points are all outside the 11 nominated I cells and lie in 7 neighboring
cells sharing changed vertices: `(0,1,0)` 7, `(0,1,1)` 16, `(1,1,0)` 18, `(1,2,1)` 6,
`(1,2,2)` 22, `(2,2,1)` 1, `(2,3,3)` 19. The worst introduced point
`(0.75, 1.75, 0.75)` is cell `(0,1,0)`, offset `(0.75,0.75,0.75)`, direction all three
log-positive components `+0.005`, and drops Y by `2.281e-4`. All 92 persistent points are
in 13 cells; 321 resolved points cover the dark-end cells that I improved.

Full-domain G3 failures under the evaluated I table total 349 mapped rows:

| family | rows | notes |
| --- | ---: | --- |
| near-neutral interiors | 181 | 89 introduced + 92 persistent; 30 cells x 27 points full domain |
| equal-grid index steps | 36 | 4.59375-5, 5.6875-6, 6.75-7, 7.8125-8 |
| equal-grid index falls | 4 | 4.59375->5, 5.6875->6, 6.75->7, 7.8125->8 |
| near-neutral offset steps | 101 | 7 failed offset lines |
| near-neutral offset falls | 26 | 7 failed offset lines |
| gray steps | 1 | `l/gray_-8 -> l/gray_-7` |
| equal-log/equal-grid profile | 0 | equal profile passes (min step >= -1e-6, fall <= 2e-6) |

Grid indices 4-8 explain the index failures:

- `4.59375 -> 5`: peak `4.59375` in cell `(4,4,4)`, trough `5.0` in cell `(5,5,5)`;
  fall `2.09098e-4`, worst step `4.96875 -> 5` `-3.10391e-5`. Peak endpoint has all 8
  nonzero vertices; trough endpoint has only `(5,5,5)`. Active endpoint vertices = 8;
  I frozen vertices touch 2 and I changed vertices touch 1, so it was structurally
  reachable under I but left unresolved.
- `5.6875 -> 6`: peak in cell `(5,5,5)`, trough `6.0` in cell `(6,6,6)`; fall
  `1.28217e-4`, worst step `5.96875 -> 6` `-2.54153e-5`; trough nonzero vertex is
  `(6,6,6)`. Active endpoint vertices = 8, all outside I frozen 48 and I changed 34:
  provably unreachable under I support.
- `6.75 -> 7` fall `8.24463e-5` and `7.8125 -> 8` fall `3.39905e-5` are likewise
  unreachable under I support (0 active vertices in I frozen/changed).
- Equal-grid 5-8 was unchanged from original because cells `(5,5,5)`, `(6,6,6)`,
  `(7,7,7)`, `(8,8,8)` were outside the I frozen 48 vertices.

Every failure row records its direction (`q_delta`, log-positive offset), both endpoint
cells, both endpoint 8 vertices and trilinear weights (sum 1), nonzero endpoint vertices,
active endpoint vertex union, path cells/vertices for fall traversal, shared/exterior
boundary, and I-support reachability. Endpoint active sets are used for reachability, not
the over-approximate path-cell union (for example the boundary step `4.96875 -> 5` has 8
active endpoint vertices and 15 path vertices).

## Proposed minimal necessary support set

Two support views are reported:

1. **Structural hitting set** (`structural_support`): 11 vertices, inclusion-minimal with a
   private failed-check witness for every kept vertex:
   `(1,1,1),(1,2,2),(2,1,0),(2,3,3),(3,3,2),(4,2,2),(5,4,3),(5,5,5),(5,5,6),(7,6,6),(7,7,7)`.
   There are 59 unique active-vertex sets of sizes 8/12/14; a pairwise-disjoint packing
   gives the necessary lower bound **8**. This is a lower bound, not a claim of global
   optimality.
2. **Capacity-minimal proposed support** (`capacity_support`): 12 vertices,
   inclusion-minimal under the first-order `|delta| <= 0.45` single-constraint capacity
   criterion; every kept vertex has a capacity deletion witness and 4 expansion vertices
   were pruned:
   `(1,1,1),(1,2,1),(1,2,2),(2,1,0),(2,3,3),(3,3,2),(4,3,2),(5,4,3),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`.

Properties of the proposed 12-vertex support:

- 3 CMY density variables per vertex = **36 variables** (or 12 if a common per-vertex shift
  is restricted); hard bound `|delta| <= 0.45`.
- All 349 failure constraints are structurally reachable and pass single-constraint
  capacity (`capacity_ok = 349`, `capacity_fail = 0`); normalized Jacobian rank is 36
  (full column rank).
- Affected cells are the closed set of all 71 cells incident to the support, including
  shared neighbor cells and exterior faces. Every affected cell contains a support vertex
  and every incident cell of every support vertex is included (`affected_cells_closed =
  True`).
- Outermost support vertex index is 8; outermost affected-cell vertex index is 9; both
  satisfy the G2 limit `<= 12`.
- The support includes diagonal vertices `(1,1,1),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`; the I
  diagonal-anchor freeze is not sufficient for the 5.6875-6 / 6.75-7 / 7.8125-8 index
  troughs and must be relaxed within the G2 limit for the next phase.
- Lower bound is 8 from structural packing; the proposed size 12 is not claimed globally
  optimal. Deletion evidence is structural-private for the 11-vertex set and
  capacity-private for the 12-vertex set.

## Joint constraints, shared cells and I protection lines

The constraint catalog keeps the full G3 domain (not only target gray patches):

| full G3 constraint group | rows |
| --- | ---: |
| gray dark steps (3 exposures x 4) | 12 |
| equal-log/equal-grid profile steps (0..14 step 1/32) | 448 |
| equal-profile fall | 1 |
| equal-grid index profile steps | 448 |
| equal-grid index profile fall | 1 |
| 10 near-neutral offset lines steps (step 1/16) | 2240 |
| 10 near-neutral offset falls | 10 |
| near-neutral interiors (30 cells x 27 points) | 810 |
| **total** | **3970** |

Joint handling explicitly covers:

- **Shared neighbor cells**: all 71 incident cells of the support are closed; constraints
  share vertices across adjacent cells, and boundary metadata counts shared cell pairs and
  exterior faces. No cell-local solve is assumed.
- **Single-step and cumulative falls**: every profile has per-step lower bounds and
  peak-to-trough fall bounds simultaneously; a fall is a difference of endpoint values,
  so endpoint active sets (not path-only vertices) are required for reachability.
- **All I protection lines (G1-G5)**: format/header/domain/determinism/rollback; G2 outer
  vertex limit 12, closed affected cells, unchanged complement and face continuity; G3
  full domain above; G4 black anchor `1.5e-4`, toe shift `4e-4`, dark spans/middle
  (`r` 5e-4..1.35e-3/mid 5e-5, `k` 1.25e-3..2.2e-3/mid 1e-4, `l` 2.5e-4..7e-4/mid 3e-5),
  optical RMSE increase `<=5e-5`, midtone/highlight `[13,64]^3` subtable plus 7 pinned
  points, existing color limits; G5 FP32-vs-FP64 paper `<=2e-5`, XYZ `<=1e-6`.
- **Precision exceptions preserved**: H `l/gray_-8` 7 q failures and strict paper
  exceptions `k/gray_-8`, `l/gray_-8`, `l/gray_-7`, `l/gray_-5`; I prior extra 65 q
  failures; no candidate GPU residual is claimed.
- **Affected-region colored/high-chroma constraints**: explicit sampling of all `9^3`
  points per closed affected cell plus support vertices, relative to the original H table
  only (no fabricated optical reference): density change `<=0.45`; near-neutral old
  `C*<1.5` new `C*<=2.2` and `DeltaE76<=2.5`; colored old `C*>=1.5` mean chroma
  retention `>=0.80`, point retention `>=0.60`, hue shift `<=20 deg`; high-chroma old
  `C*>=3` point retention `>=0.60`, hue shift `<=20 deg`.

## Feasibility evidence and uncertainty classes

- **Structural reachability**: 349/349 failures reachable under the proposed support;
  349/349 capacity-ok; rank 36 full column rank. Under I support 304/349 are structurally
  reachable and 45 are provably unreachable under the I changed/frozen supports,
  including the three index falls 5.6875->6, 6.75->7, 7.8125->8 and their steps, plus
  offset failures in cells outside I frozen 48. `4.59375->5` is reachable under I but was
  not fixed by I.
- **Numerical evidence**: first-order bound/capacity tests pass all 349 rows; bounded
  projected-gradient and Hildreth relaxations did not converge within fixed test sweeps
  (`1500` projection iterations / `800` Hildreth sweeps), so linearized feasibility is
  unresolved evidence, not a proof of infeasibility.
- **Colored-region evidence on the evaluated I table** (71 cells x `9^3` = 51,759
  samples): max density change `0.21326` (0 failures); old `C*>=1.5` count 20,952 with
  mean retention `0.93944` (passes the mean threshold) but 2,271 samples below 0.80,
  minimum `0.3855`, 598 below 0.60 and 198 hue shifts above 20 deg; near-neutral new
  `C*` max `1.5065` (passes `<=2.2`) but `DeltaE76` max `2.7560` with 32 samples above
  2.5; original `C*>=3` count is **0** (max original `C* = 2.0638`), so high-chroma
  retention/hue evidence is **N/A** in this affected region and no high-chroma safety is
  claimed. `optical_reference_used = False`.
- **Solving unknown**: nonlinear joint feasibility is not solved; no new candidate exists
  in phase 1. `provably_infeasible_global = None`; no global infeasibility or global
  optimality claim is made.

## Solving budget for later generator

- Variables: 36 CMY density shifts (12 vertices x 3), hard bounds `|delta| <= 0.45`
  (common-shift restricted mode would be 12 variables).
- Constraints: 3,970 full-domain G3 rows plus 349 monitored failure rows; affected-region
  color evidence uses 51,759 samples (active-set/aggregated handling expected).
- Jacobian: analytic trilinear/scan gradient; about `3970 x 36` entries for the G3 block.
- Proposed solver: CPU-only two-stage trust-region SQP/interior-point; active-set
  reduction for color samples; no GPU.
- Budget: `<=40` outer iterations, `<=120` Jacobian evaluations, `<=400` function
  evaluations, `<=180 s` wall time. Stop rule: if frozen gate constraints still fail
  after budget, close unchanged; no second candidate/tuning without new authorization.

## Prechecks, counterexamples and dynamic runs

- `test_raw02j_scope.py` checks reconstruction counts, 89/92/321/308, 7 introduced cells,
  worst point drop, 4-8 index falls/steps, endpoint weights and nonzero sets, path-vs-
  endpoint active-set distinction, gray/equal profile, boundaries, optical reference
  policy.
- `test_raw02j_scope_constraints.py` checks structural support size 11/lower bound 8/private
  deletion witnesses, capacity support size 12/closure/outer limit/capacity deletion
  witnesses, I-support unreachability and DOF mapping, full constraint catalog and H/I
  exceptions, optical-reference no-fabrication, color evidence/N-A high-chroma status,
  counterexamples rejecting out-of-limit/duplicate/empty support, and analyze JSON
  serialization.
- Gate test run `run_4c3bf7b875aa-J-D-21` (`--kind test --wait 1800`): 10 tests, OK,
  exit 0. Dynamic exploration and CLI runs were serial gate tests `J-D-01`..`J-D-20`; no
  GPU, no candidate generation, no other session's outputs.
- Open items for coordinator: C written release still pending; proposed support includes
  diagonal vertices (requires relaxing I diagonal freeze within G2); 12-vertex support is
  not proven globally optimal (lower bound 8); nonlinear feasibility is unknown; high-
  chroma affected-region evidence is N/A because `C*>=3` count is 0; no fabricated optical
  reference or GPU claim.
