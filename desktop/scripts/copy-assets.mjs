// copy-assets.mjs — shared runtime assets copied into `public/` (generated,
// gitignored) before `vite` runs:
//   - StockCatalog.json and FilmCovers from the shared FilmStocks assets
//   - licence texts from the macOS resources
//   - PatrickHand & MaShanZheng fonts (from engine/resources_product/fonts/ — SSOT)

import { cpSync, mkdirSync, readdirSync, rmSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const filmStocks = resolve(here, '../../assets/FilmStocks');
const app = resolve(here, '../../modern_UI/Spektrafilm/Spektrafilm/Resources');
const out = resolve(here, '../public/assets');
mkdirSync(out, { recursive: true });
cpSync(resolve(filmStocks, 'StockCatalog.json'), resolve(out, 'StockCatalog.json'));
cpSync(resolve(filmStocks, 'FilmCovers'), resolve(out, 'FilmCovers'), { recursive: true });
rmSync(resolve(out, 'licenses'), { recursive: true, force: true });
mkdirSync(resolve(out, 'licenses'), { recursive: true });
for (const f of readdirSync(resolve(app, 'Licenses'))) {
  if (!f.endsWith('.txt')) continue;
  // The GPL text is the product's own licence; ship it under the product's name.
  const name = f === 'SpektraLab-GPL-3.0.txt' ? 'ClearRoll-GPL-3.0.txt' : f;
  cpSync(resolve(app, 'Licenses', f), resolve(out, 'licenses', name));
}

// Instant-print caption fonts: single source of truth under engine/resources_product/fonts/.
const fontsSrc = resolve(here, '../../engine/resources_product/fonts');
const fontsOut = resolve(here, '../public/fonts');
rmSync(fontsOut, { recursive: true, force: true });
mkdirSync(fontsOut, { recursive: true });
for (const f of [
  'PatrickHand-Regular.ttf',
  'PatrickHand-OFL.txt',
  'MaShanZheng-Regular.ttf',
  'MaShanZheng-OFL.txt',
]) {
  cpSync(resolve(fontsSrc, f), resolve(fontsOut, f));
}

console.log('assets: copied to public/assets and public/fonts');
