# BlueNeg “Fuji 400” identity — verification result

**Result: not verifiable.**  The dataset labels the stock only as “Fuji 400”;
it does not identify a product, generation, or emulsion code.  The X-TRA 400
mapping that P1a briefly used is therefore **removed** rather than shipped.

## What the public record actually says

| source | evidence |
|---|---|
| `meta.json` | `film_type: "Fuji 400"` only; no product name, no edge code |
| BlueNeg paper | the film-type sentence lists “Kodak Gold 100-5, Kodak Gold 200, Kodak Gold 400, Konica Super XG 100, and Fuji 100, etc.” — no Fuji 400 product code |
| BlueNeg supplement | metadata description only; no film-type table beyond the same fields |
| DNG scan geometry | 6744×10152 at 7200 dpi = 23.8×35.8 mm — the frame area, no 35 mm rebate; enhanced top/bottom/left/right strips show **no edge markings** |
| capture date | `199807A/B` = July 1998 |

The negative itself is therefore the only remaining witness, and the scans
were cropped to the image area.  There is no “SUPERIA”, “X-TRA”, “SUPER G”
or frame code to read.

## Why the date is not enough

Fujicolor Superia was introduced ca. 1998 and replaced the earlier Super G
Plus line (Wikipedia, *Fujifilm Superia*, history section).  July 1998 frames
could be either:

- **Fujicolor Superia 400** (new stock; sold as Superia X-TRA 400 outside Japan), or
- **Fujicolor Super G Plus 400** (remaining old stock).

The dataset does not record which.  Both are “Fuji 400” on a sleeve note.

## Consequence for P1a

- The 8-frame Fuji 400 data remain a **data asset**
  (`GRAIN-COLOR-FUJI400.json`, medians 14.5/13.8/12.3 µm).
- The `fujifilm_xtra_400` clump row and its gate are **removed**.  Shipping
  them would assert a stock identity the source cannot support.
- If the film box/sleeve, an uncropped scan with edge markings, or the
  dataset author's confirmation identifies the product, the measured clump
  (`6.9/6.7/6.0` µm) can be re-enabled in one row and gated again.

## Sources

- BlueNeg dataset `meta.json`, `README.md`, ICCV 2025 paper and supplemental
  (HuggingFace `ttgroup/blueneg-release`; CVF open access).
- Wikipedia, *Fujifilm Superia* — introduction c. 1998, replacement of Super G
  Plus; used only for the product timeline, not as a film-identity proof.