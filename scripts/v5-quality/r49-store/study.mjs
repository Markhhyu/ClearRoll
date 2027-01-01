// Run from a checkout. Reuse an installed desktop esbuild, never write into node_modules.
import { createRequire } from 'node:module';
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { resolve, join } from 'node:path';
import { execFileSync } from 'node:child_process';
import assert from 'node:assert/strict';

const here = import.meta.dirname;
const root = resolve(here, '../../..');
const src = join(root, 'desktop/src');
const require = createRequire(import.meta.url);
const [build, out, modules] = process.argv.slice(2, 5).map(x => resolve(x));
const task = process.argv[5] ?? 'exercise';
assert(['exercise', 'order', 'binding'].includes(task));
const bundler = require(join(modules ?? join(root, 'desktop/node_modules'), 'esbuild'));
const exe = process.platform === 'win32' ? '.exe' : '';
mkdirSync(out);
const bank = readFileSync(join(root, 'engine/tests/imaging_next/camera/transfer/evidence.json'));
const digest = createHash('sha256').update(bank).digest('hex');
assert.equal(digest, '489ba24c00dff0ce63f074c7bb0c8a21bc7b78dc6b188ae075edd002c56e3009');
const entry = join(out, 'study.cjs');
await bundler.build({
  entryPoints: [join(here, task + '.mjs')], outfile: entry, platform: 'node',
  format: 'cjs', bundle: true, alias: { '@shared': join(src, 'shared') },
  plugins: [{
    name: 'isolated-ports',
    setup(b) {
      b.onResolve({ filter: /^\.\.\/(platform|i18n|ports\/(host|frameCache|exportHost|packs)|app\/libraryActions)$/ },
        a => ({ path: a.path, namespace: 'stub' }));
      b.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({
        contents: [
          'export const platform = () => globalThis.ports, hostPort = platform, exportHostPort = platform;',
          'export const baseName = x => x, dirName = () => "", joinPath = (d,n) => d + "/" + n;',
          'export const t = key => key, notifyLibraryRecipeSaved = () => {};',
          'export const frameCache = () => ({ available: () => false }), packPort = () => {throw Error("unexpected pack")};',
        ].join('\n'),
      }));
    },
  }],
});
const adapter = join(build, 'target/debug/workspace-check' + exe);
const save = (file, value) => writeFileSync(join(out, file), JSON.stringify(value, null, 2) + '\n', { flag: 'wx' });
const api = require(entry);
if (task === 'order') {
  save('order.json', await api.orderCases());
} else if (task === 'binding') {
  save('binding.json', await api.bindCases(adapter, out, JSON.parse(bank)));
} else {
  const trial = await api.exercise(adapter, out, JSON.parse(bank));
  const native = execFileSync(join(build, 'publish' + exe), [join(out, 'targets')], { encoding: 'utf8', timeout: 15000 });
  const publication = native.trim().split(/\r?\n/);
  assert.equal(publication.length, 14);
  save('evidence.json', { digest, ...trial, publication });
}
console.log('completed', task);
