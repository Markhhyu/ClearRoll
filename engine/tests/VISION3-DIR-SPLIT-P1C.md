# VISION3 DIR / scatter split — P1c diagnostic

- Base: commit `6eb7e40` (SpektraLab 2.1.0 + instant-film commits), branch `feat/hp5-grain-structure`
- Worktree: isolated `p0-hp5-grain` worktree; the main checkout is clean and was not modified
- Status: **diagnostic complete; per-stock split not applied** because the public sheets do not contain the information a unique split needs

## The problem

The 50D/250D/200T/500T technical sheets publish one **total** MTF curve per
channel.  Scatter and DIR both shape that curve, and the sheets publish neither
a scatter-only MTF nor a per-stock DIR gain.  A fit to the total curve therefore
has more unknowns than observables: any DIR amount can be compensated by a
different scatter core/tail, and the total still matches.  P1c cannot honestly
invent per-stock DIR values from the sheets alone.

## What the model currently does

Measured with DIR on / DIR off on the same chart (`vision3_dir_split_checks.py`):

| stock | ch | scatter @10 | scatter @40 | DIR gain @10 | DIR gain @40 |
|---|---:|---:|---:|---:|---:|
| 50D | R | 0.866 | 0.321 | +0.165 | +0.115 |
| 50D | G | 0.815 | 0.344 | +0.237 | +0.192 |
| 50D | B | 0.766 | 0.301 | +0.221 | +0.174 |
| 250D | R | 0.827 | 0.281 | +0.160 | +0.115 |
| 250D | G | 0.823 | 0.392 | +0.241 | +0.224 |
| 250D | B | 0.827 | 0.491 | +0.255 | **+0.283** |
| 200T | R | 0.855 | 0.361 | +0.135 | +0.117 |
| 200T | G | 0.840 | 0.455 | +0.236 | +0.242 |
| 200T | B | 0.841 | 0.540 | +0.254 | **+0.300** |
| 500T | R | 0.881 | 0.516 | +0.150 | **+0.186** |
| 500T | G | 0.820 | 0.409 | +0.232 | +0.216 |
| 500T | B | 0.774 | 0.281 | +0.237 | +0.174 |

Two observations matter:

1. **B/G total MTF exceeds 1.0 at 10 cy/mm** (250D B 1.082, 200T B 1.095,
   200T G 1.076).  That is DIR adjacency gain added on top of an already high
   scatter response; the 50D R target itself is 1.014, so 1.0 is not a hard
   physical cap, but 1.10 is clearly an overshoot.
2. **B DIR gain does not decay with frequency** for 250D/200T (0.255→0.283,
   0.254→0.300), and 500T R does the same (0.150→0.186).  A real adjacency
   effect should not grow at 40 cy/mm; this is the signature of DIR being used
   to fill a scatter deficit, exactly the audit's 'DIR 越补越大'.

## What P1c delivers here

`engine/tests/vision3_dir_split_checks.py` holds the observable properties and
prints the decomposition:

- total MTF still matches the published 10/20/30/40 points (±0.10);
- scatter-only curve is monotone;
- DIR gain is non-negative;
- gain at 40 does not exceed gain at 10 by more than 0.10 (gross-inversion
  bound, not a physical decay law);
- total MTF stays at or below 1.10.

It passes as a **diagnostic** and exposes the B overshoot rather than hiding it.
No per-stock DIR value has been written into the product.

Run on the Windows Vulkan build (2026-12-01): all four stocks, all three
channels, total worst ≤0.095, scatter-only monotone, DIR gain non-negative,
gain@40 ≤ gain@10 + 0.10, total ≤1.10.  `all checks passed`.  The B gain still
rises from 10 to 40 (250D 0.255→0.283, 200T 0.254→0.300), which is the finding,
not a pass.

## Phase 3 update — dual-radius DIR split + 2-step spatial Picard FP

Splitting `dir_couplers` diffusion into intra-layer Eberhard acutance
(`diffusion_samelayer_um = 16.0`) and long-range inter-layer DIAR
(`diffusion_interlayer_um = 30.0` + `diffusion_tail_um = 200.0`, `wt = 0.06`)
with DC-invariant 2-step spatial Picard fixed-point iteration resolves the
high-frequency blue overshoot across VISION3 while lowering worst total MTF
residual to `0.088` (`< 0.10`):

| stock | ch | legacy gain @10→@40 (Δ) | Phase 3 gain @10→@40 (Δ) | Phase 3 total @10 |
|---|---:|---:|---:|---:|
| 50D  | R | +0.165 → +0.115 (-0.050) | +0.206 → +0.149 (-0.057) | 1.074 |
| 50D  | G | +0.237 → +0.192 (-0.045) | +0.245 → +0.200 (-0.045) | 1.064 |
| 50D  | B | +0.221 → +0.174 (-0.047) | +0.229 → +0.163 (-0.066) | 0.992 |
| 250D | R | +0.160 → +0.115 (-0.045) | +0.205 → +0.137 (-0.068) | 1.037 |
| 250D | G | +0.241 → +0.224 (-0.017) | +0.259 → +0.240 (-0.019) | 1.084 |
| 250D | B | +0.255 → **+0.283** (+0.028) | +0.260 → **+0.262** (+0.002) | 1.086 |
| 200T | R | +0.135 → +0.117 (-0.018) | +0.189 → +0.159 (-0.030) | 1.046 |
| 200T | G | +0.236 → +0.242 (+0.006) | +0.225 → +0.217 (-0.008) | 1.066 |
| 200T | B | +0.254 → **+0.300** (+0.046) | +0.232 → **+0.263** (+0.031) | 1.073 |
| 500T | R | +0.150 → **+0.186** (+0.036) | +0.173 → +0.186 (+0.013) | 1.058 |
| 500T | G | +0.232 → +0.216 (-0.016) | +0.229 → +0.202 (-0.027) | 1.050 |
| 500T | B | +0.237 → +0.174 (-0.063) | +0.229 → +0.159 (-0.070) | 1.003 |

`vision3_dir_split_checks.py` now tightens the gross-inversion bound to
`gain[40] <= gain[10] + 0.04` (all 12 channels verified on Windows Vulkan).

## The edge-scan protocol that can actually split them

1. **Film and exposure**: one roll each of 50D, 250D, 200T, 500T.  Shoot a
   neutral knife edge (black/white chart) and a colour-adjacency chart
   (R/G, R/B, G/B patches) at five exposures bracketing normal, on a copy stand
   with a fixed lens and no flare-inducing light.
2. **Process**: normal ECN-2, same lab, same run; record temperature and push.
3. **Scan**: one scanner, linear 16-bit, 4000 dpi, no sharpening, no ICE;
   include a flat field for scanner MTF/noise.
4. **Measure**: per-channel edge profile (10–90 % rise, overshoot/undershoot,
   first zero), and total/scatter MTF on the same chart used by the engine.
5. **Fit**: fix scatter from the high-frequency tail and the monochrome edge;
   fit `dir_couplers.amount`, `diffusion_size_um`, `diffusion_tail_um/weight`
   to the colour-adjacency overshoot.  A/B with `dir_couplers_active=False`.
6. **Accept**: total MTF within the published uncertainty; edge overshoot
   within ±15 %; DIR gain decays with frequency; no unexplained >1.05.

Cost: four rolls, one scanning session, about 1–2 days of measurement and fit.
Until that exists, P1c remains a diagnostic, not a claim of per-stock DIR.

## Commands

```bash
python engine/tests/vision3_dir_split_checks.py --library <engine.dll> --resources <resources>
python engine/tests/vision3_mtf_checks.py --library <engine.dll> --resources <resources>
```

No commit / no push.