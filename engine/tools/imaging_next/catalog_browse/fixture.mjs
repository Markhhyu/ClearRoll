import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { mkdirSync, copyFileSync, writeFileSync, existsSync, statSync } from 'node:fs';
import assert from 'node:assert/strict';
import { fresh, trial } from './instance.mjs';

export const plan = {
  primary: [100000, 20000, 'AB BA BA AB AB BA'],
  small: [6000, 1200, 'AB BA'],
  sparse: [100000, 2000, 'AB BA'],
  cluster: [100000, 60000, 'AB BA'],
};
export const sha = text => createHash('sha256').update(text).digest('hex');
export const key = i => 'CR_' + String(i).padStart(6, '0') + '.jpg';

export function fixture(group, folder) {
  const [n, count] = plan[group];
  const step = n / count;
  const all = [], pick = [], reject = [];
  const rows = Array.from({ length: n }, (_, i) => {
    const match = group === 'cluster' ? i >= (n-count)/2 && i < (n+count)/2
      : i % step === Math.floor(step / 2);
    const flag = match ? 'pick' : 'reject';
    const name = key(i);
    const path = join(folder, name);
    all.push(path);
    (match ? pick : reject).push(path);
    return { path, folder, name, flag, rating: i % 6, label: 'none', edited: false, thumb: true,
      filmStock: null, size: 1, importedAt: i+1, mtimeMs: n-i, keywords: [] };
  });
  assert.equal(pick.length, count);
  // Warm thumbnails for all possible virtual windows at the top. The rest are metadata.
  const assets = [...new Set([all, pick, reject].flatMap(paths => paths.slice(0, 256)))];
  return { group, folder, rows, all, pick, reject, assets };
}

const directory = profile => join(profile, 'app', 'data', 'Catalog');
const db = profile => join(directory(profile), 'catalog.sqlite');

export async function seed(options, data) {
  const { profile } = options;
  mkdirSync(data.folder);
  await trial(options, async page => {
    assert.equal(await page.evaluate(() => window.__CLEARROLL_TEST__.libraryGetEntries().total), 0);
    const jpeg = await page.evaluate(async folder => {
      await window.__TAURI_INTERNALS__.invoke('catalog_db_save', { catalog: {
        version: 1, folders: [{ path: folder, addedAt: 1 }], entries: [], collections: [],
        smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1,
      } });
      const canvas = document.createElement('canvas');
      canvas.width = 768;
      canvas.height = 512;
      const ctx = canvas.getContext('2d');
      const gradient = ctx.createLinearGradient(0, 0, 768, 512);
      gradient.addColorStop(0, '#183d56');
      gradient.addColorStop(.5, '#e7cc99');
      gradient.addColorStop(1, '#883a22');
      ctx.fillStyle = gradient;
      ctx.fillRect(0, 0, 768, 512);
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(100, 100, 50, 50);
      return canvas.toDataURL('image/jpeg', .9).split(',')[1];
    }, data.folder);
    for (const path of data.assets) writeFileSync(path, Buffer.from(jpeg,'base64'), { flag:'wx' });
    for (let i=0; i<data.rows.length; i+=1000) {
      await page.evaluate(entries => window.__TAURI_INTERNALS__.invoke('catalog_db_upsert_entries',
        { entries, updatedAt: 1 }), data.rows.slice(i, i+1000));
    }
  });
  assert(statSync(db(profile)).size > 0);
}

export function cloneProfile(seedProfile, destination, data) {
  const profile = fresh(destination);
  const thumbs = join(directory(profile), 'thumbs');
  mkdirSync(thumbs, { recursive: true });
  copyFileSync(db(seedProfile), db(profile));
  // The Tauri process has exited, but SQLite may leave committed frames in
  // the WAL. Duplicate both immutable files and let each arm rebuild its SHM.
  if (existsSync(db(seedProfile)+'-wal')) copyFileSync(db(seedProfile)+'-wal',db(profile)+'-wal');
  for (const path of data.assets) copyFileSync(path, join(thumbs, sha(path)+'.jpg'));
  return profile;
}
