# HP5 Plus grain — P0 / P0.1

- Base: commit `6eb7e40` (SpektraLab 2.1.0 + the other session's instant-film commits, 2026-11-30), branch `feat/hp5-grain-structure`
- Worktree: `E:/deepseekHerness/wt/p0-hp5-grain`; the shared `SpektraLab-work` tree is clean at `6eb7e40` and was not modified
- Scope: HP5 Plus only. P0: clump/amplitude. P0.1: folded-Poisson third moment.

## Public source

grainifier, *frame statistics dataset 2026.08*, DOI 10.5281/zenodo.22170495, **CC BY 4.0**;
software MIT, https://github.com/grainifier/grainifier. Profile `hp5-plus-ei1600.json`:
494 frames, Nikon Coolscan V ED, 4000 dpi (6.35 µm/px), linear transmittance DNG.

Measured plane-detrended autocorrelation at 6.35 µm/px:

| quantity | measured | engine before | engine after |
|---|---:|---:|---:|
| autocorrelation lag 1, x | 0.62 | 0.961 | 0.674 |
| autocorrelation lag 1, y | 0.45 | 0.961 | 0.674 (isotropic) |
| 1/e correlation length | 0.70 px = 4.4 µm | 8.53 px = 54 µm | 0.80 px = 5.1 µm |
| per-pixel sigma vs old | real 50D audit ~2.1x | 1.0x | 2.08x |
| 48 µm aperture sigma vs old | unchanged | 1.0x | 0.94x @6.35 / 1.12x @13.85 |

The engine's realized 5.1 µm is inside the 4.4 µm ±20% band. At the product's
coarser tiers (≥9 µm/px) the 5.5 µm clump is sub-pixel and the grain becomes white
at the pixel scale; that is the sampling limit, not a regression.

## P0 — code changes

| file | change |
|---|---|
| `engine/src/core/params.hpp` | `apply_stock_grain_structure` declaration; `folded_poisson` field |
| `engine/src/core/params.cpp` | `kStockGrainStructures` (HP5: clump 5.5 µm, amplitude_scale 0.31, folded true) |
| `engine/src/pipeline/engine.cpp` | call on `open` and on a stock change |
| `engine/tests/grain_hp5_checks.py` | structure, aperture, per-pixel, sampling-limit, skew and 50D isolation gates |

`amplitude_scale` is a **model compensation**, not a film RMS: the continuous
`aperture_variance_retention` no longer describes a sub-pixel clump. 0.31 keeps
the measured 48 µm aperture sigma at 0.94x (6.35 µm/px) and 1.12x (13.85 µm/px).

`SPK_GRAIN_STRUCTURE_OFF=1` restores the global clump and the original Poisson draw
exactly for A/B tests; it is not on the wire and has no product meaning.

## P0.1 — folded-Poisson skew

The original `layer_draw` is a Poisson draw, whose third moment is positive at
every density. The measured HP5 profile is +0.93 at low density and −0.26 at high
density. P0.1 adds a fixed-n binomial-like draw, selected by the same per-stock
table and passed through the last float of the grain parameter buffer:

- `p ≤ 0.5`: `Poisson(n p)` standardised to the binomial variance `n p (1-p)`;
- `p > 0.5`: the same on the minority side, `n − Poisson(n (1-p))`, mirrored back.

This is a **binomial-shape approximation**, not an exact binomial sampler; it keeps
the mean at `d`, gives the binomial variance, and changes the third moment's sign
at half density. It is enabled only for HP5; `folded = 0` is the original path and
50D is byte-identical (verified).

The flag rides in one extra float at the end of the existing grain parameter
buffer (`lp[12]` simple, `lp[36]` layered), so no new binding, wire field or
resource is added. The same change is in `spk_common.h` / `grain.metal` and
`spk_rng.glsl` / the three Vulkan grain shaders; only the Windows Vulkan build
was compiled and run here.

The measured gate is print-space (what the person sees), so its magnitudes are
smaller than the density-domain target:

| input | base skew | folded skew |
|---:|---:|---:|
| 0.02 (low) | +0.093 | **+0.255** |
| 0.18 (mid) | +0.048 | **−0.059** |
| 0.65 (high) | −0.014 | **−0.183** |

The sign change and the monotone fall with exposure are gated; the absolute
density skew is not, because the print curve compresses it. The target density
curve is +0.93 → −0.26.

## Gate

```bash
python engine/tests/grain_hp5_checks.py --library <engine.dll> --resources <resources>
```

Passed on the Windows Vulkan build (MinGW g++ 15.2, 2026-11-30):

```
6.35 um/px: base lag1 0.961  1/e 8.53px  ap48 329.4  pix 415.7
            HP5  lag1 0.674  1/e 0.80px  ap48 310.8  pix 865.4  skew -0.007
13.85 um/px: base lag1 0.812 ap48 354.6; HP5 lag1 -0.016 ap48 395.7
P0.1 skew: base +0.093/+0.048/-0.014; folded +0.255/-0.059/-0.183
50D max |diff| on/off = 0
all checks passed
```

Also re-ran `grain_physical_checks.py` (50D 36–41 µm unchanged),
`grain_stock_checks.py` (T1/T2/T3 unchanged), and `vision3_50d_checks.py`
(MTF, amplitude, push/warm, seed, ordering all pass) after P0.1; the folded
path is HP5-only and 50D is byte-identical in the new gate.

## Caveats

- The public profile is **HP5+ EI 1600**; the product profile is **HP5 Plus at EI 400**.
  The correlation structure is used as the measured shape; the existing 48 µm
  amplitude anchor is deliberately kept, not replaced by the EI 1600 amplitude.
- P0.1 is a distribution approximation. It reproduces the measured *sign and trend*
  of the third moment; it does not claim an exact density-domain skew. At
  13.85 µm/px the per-pixel contrast is ~2.8x the old model (2.08x at 6.35 µm/px),
  while the 48 µm aperture is 1.12x. The render has no scanner PSF, so a real
  4000-dpi scan is smoother at that pitch; a 1:1 visual review is still required.
- HP5 Plus and (P1a) Fujifilm Pro 400H have rows.  The other B&W and colour
  stocks keep the global clump and the Poisson draw until measured data exists.
- The Vulkan shaders were built and tested; the Metal source was updated in the
  same change but no macOS build was run here.
- No commit / no push. This worktree was rebased onto `6eb7e40` after the other
  session committed its instant-film work; the shared tree was only read, never
  modified.