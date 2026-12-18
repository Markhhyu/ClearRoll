// Run from the research checkout. Only an in-memory Vite overlay is built.
import { createRequire } from 'node:module';
import { resolve, relative } from 'node:path';
import { pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync } from 'node:fs';
import { transform } from './overlay/index.mjs';

const desktop = resolve(import.meta.dirname, '../../../../desktop');
const require = createRequire(resolve(desktop, 'package.json'));
const { build } = await import(pathToFileURL(require.resolve('vite')));
const seen = new Set();
let observedTransport = false;
const targets = ['src/state/library.ts', 'src/adapters/catalog/sqliteCatalog.ts', 'src/windows/LibraryView.tsx'];
process.chdir(desktop);
mkdirSync('../build', {recursive:true});
const outDir = mkdtempSync(resolve('../build/catalog-browse-'));
await build({
  root: desktop,
  // Separate output, even if an existing ordinary dist/ is present.
  build: { outDir, emptyOutDir:false },
  plugins: [{
    name: 'isolated-catalog-research', enforce: 'pre',
    transform(source, id) {
      const key = relative(desktop, id).replaceAll('\\', '/');
      if (key === 'node_modules/@tauri-apps/api/core.js') {
        const call = 'return window.__TAURI_INTERNALS__.invoke(cmd, args, options);';
        assert.equal(source.split(call).length, 2);
        observedTransport = true;
        // The native transport is immutable. Observe the actual API call, without
        // replacing it or adding a promise continuation during timed trials.
        return source.replace(call, `
          if (cmd === 'catalog_db_query' && window.__studyIpc) {
            const audit = window.__studyIpc;
            audit.n++;
            if (audit.detail) {
              const call = {query: args.query};
              audit.detail.push(call);
              const value = await window.__TAURI_INTERNALS__.invoke(cmd, args, options);
              call.paths = value.entries.map(e => e.path);
              call.cursor = value.nextCursor;
              return value;
            }
          }
          ${call}`);
      }
      if (!targets.includes(key)) return;
      const code = transform(key, source);
      assert.notEqual(code, source, key);
      seen.add(key);
      return { code, map: null };
    },
  }],
});
assert.deepEqual(seen, new Set(targets));
assert(observedTransport);
console.log(JSON.stringify({build:{frontendDist:outDir}}));
