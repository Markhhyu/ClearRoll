# VISION3 250D / 200T / 500T — MTF P1b

- Base: commit `6eb7e40` (SpektraLab 2.1.0 + instant-film commits), branch `feat/hp5-grain-structure`
- Worktree: `E:/deepseekHerness/wt/p0-hp5-grain`; the shared `SpektraLab-work` tree is clean and was not modified
- Scope: per-stock scatter (`scatter_core_um`, `scatter_tail_weight`) for the three non-50D VISION3 cinema negatives

## Sources

| stock | document | page | chart |
|---|---|---|---|
| 250D | `5207_SS_4pgs.pdf` | 2 | Modulation-Transfer Curves |
| 200T | `5213_SS_4pgs.pdf` | 2 | Modulation-Transfer Curves |
| 500T | `5219_TI2647.pdf` | 3 | Modulation Transfer Function Curves |

The 250D/200T charts are raster and small (about 10–15 px per log decade in the
source render); 500T is a vector page.  Targets were read at 10/20/30/40 cy/mm
with about **±0.05** uncertainty.  The gate tolerance is 0.10, the same as the
50D gate, because the source does not support a tighter number.

## Targets (relative to 3 cy/mm)

| stock | channel | 10 | 20 | 30 | 40 |
|---|---:|---:|---:|---:|---:|
| 250D | R | 0.963 | 0.771 | 0.574 | 0.410 |
| 250D | G | 1.000 | 0.929 | 0.765 | 0.617 |
| 250D | B | 1.000 | 1.000 | 0.840 | 0.728 |
| 200T | R | 0.975 | 0.874 | 0.659 | 0.455 |
| 200T | G | 1.000 | 1.000 | 0.855 | 0.666 |
| 200T | B | 1.000 | 1.000 | 0.923 | 0.784 |
| 500T | R | 0.980 | 0.950 | 0.840 | 0.700 |
| 500T | G | 0.970 | 0.900 | 0.770 | 0.630 |
| 500T | B | 0.950 | 0.800 | 0.580 | 0.440 |

## Fitted scatter

| stock | `scatter_core_um` R/G/B | `scatter_tail_weight` R/G/B |
|---|---|---|
| 250D | 5.22 / 3.44 / 1.57 | 0.448 / 0.488 / 0.569 |
| 200T | 4.21 / 3.17 / 0.83 | 0.391 / 0.441 / 0.510 |
| 500T | 3.22 / 3.10 / 3.16 | 0.363 / 0.498 / 0.701 |

Fitted with `scipy.optimize.least_squares` on the 12 published points per stock,
with DIR and the halation back-reflection held at their global values.  The 50D
pair (`5.27/3.99/2.00`, `0.301/0.497/0.760`) is untouched.

## Gate

```bash
python engine/tests/vision3_mtf_checks.py --library <engine.dll> --resources <resources>
```

Passed on the Windows Vulkan build (MinGW g++ 15.2, 2026-12-01):

```
250D R worst 0.024  G worst 0.065  B worst 0.082
200T R worst 0.046  G worst 0.076  B worst 0.095
500T R worst 0.051  G worst 0.082  B worst 0.061
all channels monotone across 10-40 cy/mm
all checks passed
```

The 50D gate (`vision3_50d_checks.py`) still passes unchanged: MTF worst 0.040,
48 µm aperture 433 counts (reference 483, sheet-calibrated), push/warm, seed and
stock ordering all green.

## Caveats

- This is a **total-MTF fit**, not a split of scatter and DIR.  The B channel's
  10–20 cy/mm response comes out above 1.0 (1.08 at 250D, 1.095 at 200T, 1.01
  at 500T) because the global DIR adds adjacency gain; the residual reaches
  0.095, i.e. the gate's 0.10 edge.  Splitting DIR per stock is P1c, not P1b.
- The 250D/200T source charts are low-resolution raster; ±0.05 is the honest
  target uncertainty.  A tight ±0.02 fit would be fitting the digitisation,
  not the film.
- Scatter also feeds the halation model, so the three stocks' highlight halos
  change with this table.  There is no separate per-stock halo gate yet.
- The fit is data-only: no wire field, profile change, UI change or new resource.
- No commit / no push.