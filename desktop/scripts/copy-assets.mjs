// copy-assets.mjs — the macOS app's data the interface reads, copied into
// `public/assets/` (generated, gitignored) before `vite` runs:
//   StockCatalog.json, the film covers, the licence texts.
// One source of truth: edit them under modern_UI/, not here.

import { cpSync, mkdirSync, readdirSync, rmSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const app = resolve(here, '../../modern_UI/Spektrafilm/Spektrafilm/Resources');
const out = resolve(here, '../public/assets');
mkdirSync(out, { recursive: true });
cpSync(resolve(app, 'StockCatalog.json'), resolve(out, 'StockCatalog.json'));
cpSync(resolve(app, 'FilmCovers'), resolve(out, 'FilmCovers'), { recursive: true });
rmSync(resolve(out, 'licenses'), { recursive: true, force: true });
mkdirSync(resolve(out, 'licenses'), { recursive: true });
for (const f of readdirSync(resolve(app, 'Licenses'))) {
  if (!f.endsWith('.txt')) continue;
  // The GPL text is the product's own licence; ship it under the product's name.
  const name = f === 'SpektraLab-GPL-3.0.txt' ? 'ClearRoll-GPL-3.0.txt' : f;
  cpSync(resolve(app, 'Licenses', f), resolve(out, 'licenses', name));
}
console.log('assets: copied to public/assets');
