# `engine/resources_product/` — the product's own data

These files are ClearRoll's, not spektrafilm's. `engine/resources/` is spektrafilm's baked output
(28 profiles, CC BY-SA 4.0, measured arrays unmodified) and stays that way; nothing here is copied
or derived from an array in it. Keeping the two directories apart is what keeps that statement true.

**Licence.** Every profile in this directory is released under **CC BY-SA 4.0**, like the upstream
profiles they sit beside: the numbers describe published film and paper behaviour, and anyone may
reuse or refit them with the same attribution the upstream licence asks for. Each file's
`metadata.license` says so, and its `metadata.datasource` names what it was built from. The
manufacturers' publications and trade names remain theirs; see the trademark paragraph at the end.
The full text is `license/SPEKTRAFILM_LICENSE.txt`.

| File | What it is | Built from |
|---|---|---|
| `profiles/kodak_tri_x_400.json` | Kodak Tri-X 400 (400TX), 135, D-76 to contrast index 0.56. One panchromatic emulsion written identically into the schema's three channels, neutral silver (`channel_model: "bw"`). | Kodak publication F-4017 (Feb 2016): spectral sensitivity and characteristic curves digitised from the PDF's vector paths. |
| `profiles/kodak_tmax_100.json` | Kodak T-Max 100 (100TMX), D-76 small tank to contrast index 0.56 (6.2 min). Same construction as Tri-X. | Kodak publication F-4016 (June 2018): spectral sensitivity and characteristic curves digitised from the PDF's vector paths. |
| `profiles/fujifilm_neopan_acros_100_ii.json` | Fujifilm Neopan 100 Acros II, 135, D-76 at the sheet's own 7¼ min (contrast index 0.57). Same construction. | FUJIFILM data sheet AF3-0258E: the charts are 300 dpi images in the PDF, traced at 600 dpi. The "spectrogram to daylight (5400K)" has a 5400 K black body divided out. |
| `profiles/ilford_hp5_plus_400.json` | Ilford HP5 Plus 400, ILFOTEC HC 1+31 for 6½ min (the one curve the sheet plots; contrast index 0.60). Same construction. The sheet's exposure axis is relative: the film is taken to have exactly its rated speed. | HARMAN technology Ltd, "HP5 PLUS Technical Information" (Nov 2018): raster charts, traced at 600 dpi. The "wedge spectrogram to tungsten light (2850K)" is taken as drawn, the reading that reproduces the daylight filter factors Ilford publishes for HP5 Plus (its motion-picture fact sheet). |
| `profiles/ilford_multigrade_iv_rc.json` | Ilford Multigrade IV RC, a variable-contrast silver paper: three emulsions, one per channel. A feasibility fit. | HARMAN technology Ltd, "MULTIGRADE RC PAPERS Technical Information" (June 2019): curve family traced from raster charts, ISO R / P tables. |
| `profiles/cinestill_800t.json` | CineStill 800T: Kodak Vision3 500T with its rem-jet removed. An **alias** (`"derived_from": "kodak_vision3_500t"`): no data of its own, only `info` keys (name, `use: still`, `antihalation: no`) laid over the base's at load time. | Nothing copied: the engine reads `engine/resources/profiles/kodak_vision3_500t.json` unmodified. The halation it selects is the engine's own back-reflection model (`halation_psf.hpp`). |
| `profiles/fujifilm_pro_160s.json` | Fujifilm Pro 160S, 135/120 colour negative, ISO 160, weak anti-halation. Additive RGB spectral sensitivity, status-M characteristic and dye-density data from the Fujifilm Professional Film Data Guide AF3-207U (2005), p.29; built with the public agx-emulsion/spektrafilm method (b2c7fe6), per-channel sensitivity normalised to the app's raw-midgrey convention. | Fujifilm data sheet curves extracted by Negs (`noahhaasis/negs`) from the PDF's vector paths; generic_a negative dye set after Giorgianni/Madden/Kriss via spektrafilm. Licensed CC BY-SA 4.0; see `research/film-data/provenance.md`. |
| `profiles/fujifilm_pro_800z.json` | Fujifilm Pro 800Z, 135/120 colour negative, ISO 800, weak anti-halation. Same construction and normalisation. | PFDG AF3-207U (2005), p.31; same Negs extraction and public profile method. Licensed CC BY-SA 4.0. |
| `profiles/fujifilm_reala_ace.json` | Fujifilm Reala Ace, 135/120 colour negative, ISO 100, weak anti-halation. Same construction and normalisation. | Fujifilm Japan data sheet 013Ai158A (1996), p.4; same Negs extraction and public profile method. Licensed CC BY-SA 4.0. |
| `profiles/polaroid_600.json` | Polaroid 600-class integral instant film, modelled as a **positive** stock: three subtractive dye layers over a warm white TiO₂ support, reversal curves, Dmax 2.05 / Dmin 0.075. Estimated, not measured. | Published facts only: the integral dye-diffusion-transfer layer order (Land patents, US 3,415,644), ISO 640, the "medium" contrast band (H&D slope 1.10–1.70), the TiO₂ white support, and the FORS dye peaks (yellow 443, magenta 562, cyan 682 nm, *Molecules* 2022). Spectral shapes and curve widths are modelled, never copied from an array in `engine/resources/`. |
| `profiles/polaroid_sx70.json` | Polaroid SX-70: the same construction at ISO 160, with a lower Dmax (1.88), a higher Dmin (0.095) and softer curves — the slow, low-contrast, warm print. Estimated. | The same published sources, plus the SX-70 data sheet (`timezfds.pdf`) for speed, contrast class and development time. |
| `profiles/fujifilm_instax_mini.json` | Fujifilm Instax mini: integral instant film at ISO 800, a cleaner white support (Dmin 0.055), a higher Dmax (2.22) and a cooler balance. Estimated. | Fujifilm's published Instax layer count (18), ISO 800, ~90 s development; dye peaks as above. Instax's layer order and dye spectra are not public. |
| `profiles/polaroid_itype.json` | Polaroid i-Type: an **alias** of `polaroid_600` (`"derived_from"`). Same 640 emulsion, no battery in the pack. | Nothing copied: the engine reads `polaroid_600.json`'s data and lays this file's `info` over it. |
| `profiles/polaroid_spectra.json` | Polaroid Spectra: an **alias** of `polaroid_600`, 640 emulsion family, 20-layer build, 9.2×7.3 cm image area. | The same alias mechanism. No public sensitometry separates Spectra from 600, so the data is the 600 estimate and the name is the only claim. |
| `profiles/fujifilm_instax_square.json` | Fujifilm Instax SQUARE: an **alias** of `fujifilm_instax_mini` (same ISO 800 emulsion), 62×62 mm image on an 86×72 mm card. | The same alias mechanism. |
| `profiles/fujifilm_instax_wide.json` | Fujifilm Instax WIDE: an **alias** of `fujifilm_instax_mini`, 99×62 mm image on a 108×86 mm card. | The same alias mechanism. |
| `paper_grades.json` | Multigrade filter 00–5 → `m_filter_neutral`, `y_filter_neutral`, `print_exposure`. The pack is the paper's; it was fitted on Tri-X and prints the other three films' mid-grey at the same density (`bw_checks.py`). | Fitted and then measured on engine renders. |
| `neutral_print_filters.json` | The filter-2 pack for (Multigrade IV RC, TH-KG3) and each of the four films, in the shape of `engine/resources/neutral_print_filters.json`. | The same fit. |

What is taken from the sheets and what is assumed is tagged inside each profile's `metadata` and
written up in `research/black-and-white-tri-x.md` and `research/black-and-white-three-more-films.md`.
"Kodak", "Tri-X", "T-Max", "Fujifilm", "Neopan", "Acros", "Ilford", "HP5" and "Multigrade" are
their owners' trademarks; the names say which published data a profile was built from.

The three instant-film profiles are **estimates by construction**, not sensitometry: Polaroid and
Fujifilm do not publish the three spectral sensitivities, Dmax/Dmin or inter-layer coefficients for
these products, and the numbers above are the modelling ranges the public record supports. They exist
so the engine can render an instant print through its existing positive-stock path without a pipeline
change; a real calibration needs the owner's own scans of a colour chart (see
`polaroid/research/polaroid-data.md` §6–§7). "Polaroid", "SX-70", "600" and "Instax" are their owners'
trademarks; the names say which product the estimate models.

The three Fujifilm colour profiles above are **not** upstream spektrafilm profiles and are not
byte-identical to the CC BY-SA profiles in `engine/resources/profiles/`. Their measured curves
come from Fujifilm publications; the per-dye spectra use the public generic_a donor because
Fujifilm does not publish per-dye spectra. The published data are the property of Fujifilm;
the profile preparation is ClearRoll's, released under CC BY-SA 4.0 with attribution to
Fujifilm, Andrea Volpato (spektrafilm method) and Noah Haasis (Negs extraction).

**In the macOS app, every build since 1.3.3** (2026-10-09; Debug only before that). The engine loads a profile from
`<resources>/profiles/<stock>.json`, so `engine/build.sh bundle` copies these profiles and this
notice into the app's `Resources/engine/`; the app lists them only where
`FeatureFlags.blackAndWhite` is on. `engine/tests/bw_checks.py` renders them from a scratch
resources directory that overlays this one on `engine/resources/`. The engine does not read `paper_grades.json` or this
directory's `neutral_print_filters.json`; a caller sends the pack on the wire.
