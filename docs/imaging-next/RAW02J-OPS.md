# RAW02J-D Operations and Scope Evidence (final cleanup)

## Status and falsification conclusion

- Static/precheck tooling and conclusion cleanup only. **No candidate or LUT was
  generated, tuned or replaced**, and none may be generated from this 26-point set.
- **R2 and C independently falsified the current 26-point set**: at cell `(8,8,7)`
  only vertex `(8,8,8)` is movable, and for the two `.005` directions the 9:1 weighted
  `dY` upper bound cannot reach `-5e-6`. The 26-point support set and all frozen math
  are retained unchanged; generation, tuning and set replacement are forbidden.
- This precheck report alone **cannot infer nonlinear feasibility**. The integrated
  review in `RAW02J.md` shows the 26-point combination is falsified.
- The base is the product original H table; RAW02I is evaluated as an old
  counterexample. The retained 12-vertex I-incremental diagnostic is historical, not
  an original-table support. The earlier 24-vertex single-peak precheck is historical;
  C proved its nonlinear capacity insufficient; this work does not revert to it.
- Inputs are public repository tables/evidence and the public synthetic grid only. No
  private images, original experiment directories, original logs, GPU, product path or
  system path were used. Dynamic work ran only through the installed experiment gate
  with temporary files in the task's dedicated output directory outside the repository.
  This document contains no machine-local paths or gate run IDs.

## Minimal interface and reproducible commands

Exclusive files in `engine/tests/imaging_next/raw02j/`:

- `raw02j_scope.py`: entry `load_evidence()` audits public H LUT, reconstructed I,
  synthetic grid, constants and precision exceptions; `scope_report()` is the retained
  historical I-349 residual diagnostic; structural/path helpers `weights_at`,
  `nonzero_vertices`, `active_for_interval`, `boundary_info`; non-overwriting
  `write_json_new`.
- `raw02j_constraints.py`: support/catalog/color/budget helpers; `constraint_catalog`,
  `color_region_evidence`, `solve_budget`, `validate_support`; CLI non-overwriting.
- `raw02j_joint.py`: `joint_analysis(sample_step=2)` for identity audit, original-table
  vs I full-domain evidence, retained 26-vertex support, conservative G2 near-neutral
  enumeration, all offset lines, prefix-max falls, actual trajectories as self-check,
  interfaces, actual-vs-linear precheck, color gate, old constraint comparison,
  falsification note and budget; CLI non-overwriting.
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
- I frozen 48 includes 5 diagonal vertices; the 34 changed vertices are all non-diagonal.
  I actual mutable vertices = 34 non-diagonal; frozen non-diagonal = 43 (34 changed + 9
  unchanged); diagonal vertices were frozen by I.

## Support sets and old-constraint comparison

### Retained 26-vertex original-table support (falsified; unchanged)

Capacity-minimal support from the original-table full-prefix failure rows under the
first-order `|delta| <= 0.45` capacity criterion (26 vertices, 78 CMY variables; every
vertex has a capacity deletion witness; structural set 11 vertices with private
witnesses; packing lower bound 10; not claimed globally optimal):

`(1,0,0),(1,1,0),(1,1,1),(1,1,2),(1,2,2),(2,1,2),(2,2,1),(2,2,2),(3,1,1),(3,3,3),(3,3,4),(3,4,3),(3,4,4),(4,3,3),(4,4,4),(5,3,3),(5,4,3),(5,5,5),(5,5,6),(5,6,5),(5,6,6),(6,6,6),(7,7,7),(7,8,7),(7,8,8),(8,8,8)`

- Structural size 11, packing lower bound 10, capacity_ok **10955/10955**, rank 78,
  closed affected cells **101**, support outermost vertex 8 and affected-cell outermost
  vertex 9 (`<=12`).
- The 8 diagonal vertices are `(1,1,1),(2,2,2),(3,3,3),(4,4,4),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`
  (including `(4,4,4)`); 18 vertices are non-diagonal.
- Boundary metadata (new semantics): for the 101 closed affected cells,
  `outer_wall_faces` and `outside_region_adjacent_faces` are reported separately;
  `shared_pair_count` is 201; legacy `exterior_faces` is retained as table outer-wall
  faces only with an explicit semantics string. Old baseline density gap is 0.
- **Old constraint comparison (retained)**: I's diagonal freeze is an I-specific
  constraint (I froze all diagonal vertices including `(4,4,4)`). The main coordinator
  allows the J precheck to count diagonal vertices; this is **not** a user authorization
  hard gate and does not block J precheck. The comparison is reported as
  `old_constraint_comparison`; diagonal inclusion is not a blocking gate for J precheck.

### Historical I-incremental diagnostic (retained)

The earlier 12-vertex set computed only from the I residual 349 rows is retained as a
historical diagnostic with legacy fixed distinct-peak pairs (4 index, 26 offset):

`(1,1,1),(1,2,1),(1,2,2),(2,1,0),(2,3,3),(3,3,2),(4,3,2),(5,4,3),(5,5,5),(6,6,6),(7,7,7),(8,8,8)`

If inheriting I, the mutable domain must merge the 34 previously changed I vertices:
12 incremental vertices union 34 I-changed vertices = 39 vertices. Original support
coverage of legacy I-349: structural 347/349, capacity 342/349. Full prefix-max I rows
(728): structural 726/728, capacity 720/728.

### 601/127 classification by family and actual sample

Classification uses family plus actual sample key (`sample_key`), never a peak
coordinate: curve steps use `(curve, step index)`, prefix falls use
`(curve, trough sample index)`, near-neutral uses `(cell, offset)`, gray uses
`(mode, step index)`.

| family | total | old-fail persistent | I-new-only regression |
| --- | ---: | ---: | ---: |
| gray_step | 1 | 0 | 1 |
| profile_step | 36 | 36 | 0 |
| profile_fall | 55 | 55 | 0 |
| offset_step | 101 | 64 | 37 |
| offset_fall | 199 | 199 | 0 |
| near_neutral | 336 | 247 | 89 |
| **total** | **728** | **601** | **127** |

The 7 regression near-neutral cells are the I-introduced cells `(0,1,0),(0,1,1),
(1,1,0),(1,2,1),(1,2,2),(2,2,1),(2,3,3)`.

## Path diagnostics: exact active_for_interval and boundary semantics

- `active_for_interval` no longer samples 33 points (which could miss narrow cross-grid
  intervals). It computes all integer grid-plane crossings along each straight segment
  and takes the midpoint of every adjacent `t` interval, with floor cell mapping at
  boundaries; it accepts `(3,)` endpoints or paired `(N,3)` arrays (gray blocks may be
  `Nx3`) and rejects mismatched shapes. It is used only for path diagnostics
  (`path_cells`, `path_vertices`, boundary metadata); endpoint weights and active vertex
  selection are unchanged, and the frozen support/math are unchanged.
- Negative tests cover: a full `(0,0,0)->(64,0,0)` crossing including every odd cell,
  diagonal crossing `(0.9,..)->(1.1,..)`, reverse direction, boundary floor single
  point, very narrow cross-grid interval, `Nx3` paired arrays, and mismatched-shape
  rejection.
- `boundary_info` now separates:
  - `outer_wall_faces`: faces whose neighbor is outside the whole 0..63 table volume;
  - `outside_region_adjacent_faces`: in-volume faces whose neighbor cell is not in the
    affected set;
  - `total_boundary_faces = outer_wall_faces + outside_region_adjacent_faces`;
  - `exterior_faces`: legacy compatibility field retained equal to `outer_wall_faces`
    only, with `exterior_faces_semantics` explicitly stating that it excludes
    in-volume faces adjacent to unaffected cells.
- CSV columns: `RAW02J-support_affected_cells.csv` has `outer_wall_faces`,
  `outside_region_adjacent_faces`, `total_boundary_faces`, legacy `exterior_faces`,
  and semantics; `RAW02J-original_failures.csv`/`RAW02J-i_failures.csv` have
  `boundary_outer_wall_faces`, `boundary_outside_region_adjacent_faces`,
  `boundary_total_boundary_faces`, legacy `boundary_exterior_faces`, semantics and
  `sample_key`. `RAW02J-interfaces.csv` distinguishes `outer_volume_wall`,
  `exterior_boundary` and `shared` faces.

## Original-table and old-I full-domain mapping

- 15 curves: equal-log 449 points, equal-index 449, 10 offset lines actual filtered
  total 2193 points (2183 steps + 2183 prefix-fall checks; not nominal 2240), and 3
  actual trajectories of 4097 points each (self-check). Total curve points 15382, steps
  15367, prefix-fall sample checks 15367.
- Conservative near-neutral G2 enumeration: all 85 cells with grid-index range `<=1`
  in outer-limit cell indices 0..12, 27 points each = 2295 points; all 442 range-`<=1`
  cells in the volume are evaluated to report out-of-G2 baseline failures.
- Gray steps 12 rows; full conservative rows = 33041 (including 24576 trajectory
  self-check rows; formal G3 rows excluding trajectory self-check = 8465), plus one G4
  dark-contrast protection row = 33042 full joint rows. Historical nominal 2240 offset
  points / old 3970-row figures are placeholders only, not actual acceptance counts.
- G3 gray-step values use `prior.patch_report` 36-point replay `old_y`/`new_y` (I new
  `l` first step `4.572793841362e-7`, about `4.573e-7`); trace-q median gradients are
  retained for first-order precheck only and marked approximate.
- H old joint failure rows = 10955: 3 gray steps + 1 dark contrast + 2832 failed steps
  + 7551 prefix-fall samples + 568 G2 near-neutral points. I new joint failure rows =
  728: 1 gray step + 137 failed steps + 254 prefix-fall samples + 336 G2 near points.
  Prefix-max violations checked every sample: H old 7551, I new 254.
- Exact existing-table feasibility: H old false; I new false. New-candidate actual
  feasibility is unknown (no candidate generated).
- Extra actual trajectories are self-check only; all 3 fail on H old (steps 680/815/815,
  max fall ~1.01e-3) and pass on I new (falls <=4.191e-9).
- Near-neutral: H old 568 in G2 (413 in I's 30 cells + 155 in 17 newly affected cells)
  plus 35 out-of-G2 high-index old failures (cells 58..63); I new 336 in G2; I-new-only
  regression 89 points in 7 cells. Original support affected near cells 57 = I30 + 27
  newly affected; complete 27-point count 1539; old failures 568, I new 336.
- Neighbour interfaces: I's own 87 cells have 192 shared + 102 exterior faces, 81
  points/face, gap 0. Original support cells have 201 shared + 175 exterior faces, old
  baseline gap 0. I evaluated on original-support affected cells shows exterior gap
  `0.2063`: this is a **splice counterexample**, not a real discontinuity of I itself.

## Bounded precheck: linear snapshot vs true feasibility

- Capacity full rank is not joint feasibility. Signed margins are preserved in
  `full_linear_precheck` (positive = violation, negative = slack; no `max(0, need)`
  clipping); zero-gradient positive rows block feasibility and can never return
  feasible; negative slack is preserved.
- Original-support first-order relaxation: 78 variables, 10955 failed rows,
  capacity_ok 10955, rank 78; bounded projection did not converge within 800 iterations
  (max normalized violation 0.5549).
- Full joint linear rows: 33042 rows (10955 old-failing, 22087 old-passing; 15367
  prefix-fall rows; 0 zero-gradient-positive rows; formal G3 8465 + trajectory self-check
  24576); bounded projection did not converge within 300 iterations (max normalized
  violation 0.5776). This is a fixed-original-peak first-order snapshot; solver
  iterations must refresh prefix peaks; it omits all G4/G5 and is **neither necessary
  nor sufficient** for true nonlinear/G4/G5 feasibility. C's `raw02j_review.py`
  separately exports per-point prefix-peak full constraints.
- I-incremental legacy diagnostic: 36 variables, 349 rows, capacity 349, rank 36;
  bounded projection/Hildreth did not converge.

## Color rules, optical boundary and data role

G4 color thresholds are preserved unchanged: dark gray D50 Lab `C*<=2.2`,
`DeltaE76<=2.5`; original `C*>=1.5` mean retention `>=80%`; original `C*>=3` pointwise
retention `>=60%`, hue `<=20 deg`; density change `<=0.45`.

- **High-chroma gap is N/A**: original `C*>=3` sample count is 0 in the affected region
  (max old `C*=2.2366`). G4 key high-chroma protection evidence is missing, so
  candidate release is blocked by G4 logic; support is not expanded for samples and no
  user authorization is requested.
- **Grid color data role**: color evidence is the old I table versus original H at
  J-support positions; it is a diagnostic of old I, **not a new candidate result**
  (`is_new_candidate_result = false`).
- Evaluated on 101 closed original-support affected cells at `sample_step=2` (2727
  samples): max density change `0.2133` (0 failures); old `C*>=1.5` count 1650, mean
  retention `0.9557`, min `0.4076`, 125 below 0.80, 55 below 0.60, 33 hue shifts
  >20 deg; near-neutral new `C*` max `1.4997`, `DeltaE76` max `2.674` with 6 above 2.5.
- Optical reference boundary: only existing synthetic chart optical Y is used where
  present; no optical reference is fabricated for uniform fields or arbitrary affected
  points (`optical_reference_used = false`).

## Hard conflicts and limitations

1. **R2/C 26-point set falsified** (`blocks_candidate=true`): at cell `(8,8,7)` only
   `(8,8,8)` is movable; two `.005` directions 9:1 weighted `dY` upper bound cannot
   reach `-5e-6`; generation, tuning and set replacement are forbidden; 26-point set
   and math retained unchanged.
2. **G4 high-chroma gap N/A** (`blocks_candidate=true` per G4 logic): zero `C*>=3`
   samples; key protection missing; no support expansion; no user authorization request.
3. **Out-of-G2 high-index H failures** (`blocks_candidate=false`): 35 old near-neutral
   failures in cells `58..63` are outside G2 outer limit 12 and reported separately.
4. **Precheck alone cannot infer nonlinearity**: integrated review in `RAW02J.md` shows
   the 26-point combination falsified; no candidate generated.
5. I-incremental inheritance requires merging 34 previously changed vertices (union 39);
   the 12-vertex set alone is not a valid original-table domain.

## Solver budget (historical precheck only; no generation allowed)

- Variables: 78 CMY density shifts (26 vertices x 3), bounds `|delta| <= 0.45`.
- Rows: 33041 conservative rows (8465 formal G3 + 24576 trajectory self-check) + 1
  dark-contrast row; 10955 original-table failing rows; 15367 prefix-fall sample checks;
  85 conservative near cells / 2295 points; 101 interface cells; 2727 color samples at
  `sample_step=2`.
- No solver run is allowed for this falsified 26-point set; the earlier budget
  (`<=60` outer iterations, `<=180` Jacobian evaluations, `<=600` function evaluations,
  `<=300 s` CPU, no GPU) is retained only as historical precheck context.

## Verification

- All 27 tests pass under the installed experiment gate; negative tests cover signed
  margins, zero-gradient positive infeasibility, tampered identity rejection, CLI
  non-overwriting, exact path crossings (narrow/diagonal/reverse/floor/Nx3), boundary
  semantics and CSV columns, 601/127 classification by family/sample, falsification and
  no-diagonal-block wording.
- CSV exports: `RAW02J-original_failures.csv` (10955 rows), `RAW02J-i_failures.csv`
  (728), `RAW02J-i_legacy_349_diagnostic.csv` (349), `RAW02J-support_vertices.csv` (26),
  `RAW02J-support_affected_cells.csv` (101), `RAW02J-near_cells.csv` (442),
  `RAW02J-curves.csv` (15), `RAW02J-prefix_fall_violations.csv` (7805),
  `RAW02J-interfaces.csv` (1128), `RAW02J-identity_audit.csv` (29).
- No GPU, no candidate/LUT generation, no other session's outputs, no push.

## CSV export field-size compatibility (J-D09)

- `RAW02J-support_vertices.csv` previously emitted the full `structural_witnesses`
  list in one field; it could exceed Python's default 131072-character CSV field limit
  and make default `csv.DictReader` raise `_csv.Error`.
- Export layer now writes `structural_witness_count` plus a single
  `structural_witness_example` for each support vertex. Full witness lists remain in
  the joint JSON under `original_support.structural_witnesses`; no witness data or math
  was changed.
- `csv.field_size_limit()` is not modified. `write_csvs` calls `validate_csv_dir`,
  which reads every exported CSV with default `csv.DictReader`; the test suite also
  reads all exported tables/fields with default `csv.DictReader` and verifies the
  default field limit remains 131072.

## Cross-platform CI test alignment (J-D10/J-D11)

- Only test assertions and this OPS note changed; production algorithms, support set
  (26 vertices), capacity identity (10955/10955), thresholds, 601/127 classification,
  counterexamples, outputs and decision logic are unchanged.
- Trajectory self-check counts are now computed on the local platform directly from
  `d.paths` + `scan` + `np.diff` (independent of the report implementation); the
  same-platform report counts must equal the local counts exactly. R4 corrected the
  earlier assumption of a three-track total conservation law: there is no such
  conservation law. Excluding the three pre-specified critical positions
  `r[2883]`, `k[2857]`, `l[3881]`, the stable old exceedance counts must be strictly
  680 / 814 / 815, sum strictly 2309. Each specified position must lie within 4e-9 of
  the original -1e-6 threshold, and its actual exceedance is computed locally with
  `np.diff` and the original threshold; the complete three-track total must equal
  exactly 2309 plus the measured exceedances of those three critical items (0..3, so
  2309..2312), not a fixed 2310. Ubuntu only confirmed `traj/r = 681`; no claim is made
  about measured k/l values or the Ubuntu total. All prefix-fall counts and cumulative
  totals remain exact, with no slack:
  trajectory prefix counts 2009/2269/1619 and total 5897; all-curve old prefix total
  7551; new prefix total 254.
- Gray `l` first step is aligned on the same machine directly to
  `prior.patch_report` 36-point replay `new_y` values (`gray_-7 - gray_-8`), with exact
  report equality, strict FAIL (`0 < step < 1e-6`, failed step 0 retained), and a finite
  cross-platform bound of 4 FP32 ULPs at the Y scale (~0.005, `~1.86e-9`); the observed Ubuntu
  difference (`4.5588240027427673e-7` vs Windows `4.572793841362e-7`, about 3 FP32
  ULPs) is inside this bound.
