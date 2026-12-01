# Colour grain stock data — P1a

- Base: commit `6eb7e40` (SpektraLab 2.1.0 + instant-film commits), branch `feat/hp5-grain-structure`
- Worktree: `E:/deepseekHerness/wt/p0-hp5-grain`; the shared `SpektraLab-work` tree was not modified
- Scope: BlueNeg colour-negative grain structure.  One engine stock (Pro 400H); two data assets (Fuji 400, Gold 400)

## Sources and samples

BlueNeg (ICCV 2025; `huggingface.co/datasets/ttgroup/blueneg-release`);
custom academic/commercial licence with the credit `Copyrighted by Tien-Tsin
Wong` and the ICCV citation.  All samples are blue-intact, 16-bit linear,
7200 dpi = 3.53 µm/px, Plustek OpticFilm 8200i:

| stock | BlueNeg label | frames / rolls | median R/G/B px | median R/G/B µm | status |
|---|---|---:|---:|---:|---|
| Fujifilm Pro 400H | `Fuji NPH400` | 10 / 4 | 3.44 / 3.35 / 3.15 | 12.1 / 11.8 / 11.1 | engine row + gate |
| Fuji 400 | `Fuji 400` (generic) | 8 / 2 | 4.10 / 3.90 / 3.48 | 14.5 / 13.8 / 12.3 | data asset only |
| Kodak Gold 400 | `Kodak Gold 400` | 10 / 1 | 3.51 / 3.65 / 3.75 | 12.4 / 12.9 / 13.2 | data asset only |

Method: 150 flat 64×64 patches per frame, plane-detrended negative density
`D = −log10(T)`, green gradient ≤0.020, density 0.3–1.5, 8×8 block-mean
variance fraction <0.45; positive autocorrelation lags +1, x/y averaged.

Outliers:

- NPH400 `19960808B-07` R/G = 6.96/6.26 px (24.6/22.1 µm), residual low-frequency
  mottle; excluded by the median.
- Fuji 400 has R/G outliers 6.56/6.46 and 5.74/6.33 px from soft scene texture;
  the median is used.
- Gold 400 `199910-23` G/B = 8.33/7.80 px (29.4/27.5 µm), night-scene mottle;
  the median is used.

## Engine mapping

| stock | engine profile | clump R/G/B µm | amplitude | gate |
|---|---|---|---|---|
| Pro 400H | `fujifilm_pro_400h` | 5.9 / 5.8 / 5.25 | T2 0.7105 unchanged | 12.1 / 11.9 / 10.9 µm, ±20% |
| Fuji 400 | **none** | — | — | data asset only; identity unverified |
| Gold 400 | **none** | — | — | data asset only; no Gold 400 profile |

**Fuji 400 identity:** BlueNeg labels it only “Fuji 400”; the paper lists
“Fuji 100, etc.”, the supplement has no product code, and the DNG is cropped
to the frame area (no edge markings).  July 1998 could be Superia 400 or
remaining Super G Plus 400.  The X-TRA 400 clump row was therefore removed
rather than shipped as a false identity; see
[`GRAIN-COLOR-FUJI400-IDENTITY.md`](GRAIN-COLOR-FUJI400-IDENTITY.md).

**Gold 400:** the product has no Gold 400 profile; `kodak_ultramax_400` is a
different, later emulsion and is not relabelled.

## Gate

`engine/tests/grain_color_checks.py` renders Pro 400H at 10,128 px
(3.55 µm/px), DIR/halation off for structure:

```
Pro 400H  R 12.1  G 11.9  B 10.9 µm   (BlueNeg 12.1/11.8/11.1)
all checks passed (20% band)
```

The before value was the global clump: 30–41 µm, i.e. the same low-frequency
cloud the B&W audit measured.

## Machine-readable data

- [`GRAIN-COLOR-P1A.json`](GRAIN-COLOR-P1A.json) — Pro 400H, 10 frames
- [`GRAIN-COLOR-FUJI400.json`](GRAIN-COLOR-FUJI400.json) — Fuji 400, 8 frames (no engine mapping)
- [`GRAIN-COLOR-GOLD400.json`](GRAIN-COLOR-GOLD400.json) — Gold 400, 10 frames (no engine mapping)

Each file has per-image integral/σD/skew, aggregate median/mean/std, source
and licence metadata.  No DNGs are redistributed.

## Caveats

- **One scanner.**  All samples are Plustek 8200i; the values are scan-domain
  and include the scanner PSF.
- **Uneven coverage.**  Pro 400H 4 rolls, Fuji 400 2 rolls, Gold 400 one 1999
  night roll.  The data assets are not stock averages.
- BlueNeg's licence is not CC-BY 4.0: credit + citation are required if the
  derived parameters are redistributed.
- Amplitude remains the existing Fujifilm T2 ratio for Pro 400H; P1a is
  structure-only.
- No wire/profile/UI change; no commit / no push.