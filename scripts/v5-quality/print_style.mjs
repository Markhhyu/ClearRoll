// Load the pinned desktop recipe code only. No network, install, UI or host.
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, realpathSync, writeFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { dirname, isAbsolute, join, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { candidate } from './recovery_patch.mjs';

export const product = '4f6d289ddb7475e8c2ad298069ee879ba3e2f8db';
const repo = resolve(import.meta.dirname, '../..');
const modules = [
  'adjustments', 'batchUndoPreview', 'clipboard', 'fileTypes', 'filmEdge', 'geometry', 'instantFrame',
  'latitude', 'librarySync', 'localAdjust', 'packRefs', 'params', 'params.generated',
  'photoScope', 'printStyle', 'protocol', 'recipeProjection', 'retouch', 'sidecar',
  'stocks', 'syncFieldDetails', 'whiteBalance',
];

export async function loadProduct(directory, { persistence = false, queueCandidate = false, closing = false } = {}) {
  if (!directory || !isAbsolute(directory)) throw Error('Supply a separate absolute scratch directory');
  const scratch = realpathSync(directory);
  if (scratch === repo || scratch.startsWith(repo + sep)) throw Error('Use a directory outside the repository');
  const root = mkdtempSync(join(scratch, 'print-style-'));
  for (const key of ['APPDATA', 'LOCALAPPDATA', 'WEBVIEW2_USER_DATA_FOLDER', 'CLEARROLL_TEST_DATA_DIR']) {
    process.env[key] = join(root, key);
  }
  function extract(file) {
    const bytes = execFileSync('git', ['show', product + ':' + file], {
      cwd: repo, timeout: 10000, maxBuffer: 8 * 1024 * 1024, windowsHide: true,
      env: { ...process.env, GIT_NO_LAZY_FETCH: '1', GIT_OPTIONAL_LOCKS: '0', GIT_NO_REPLACE_OBJECTS: '1' },
    });
    const path = join(root, file);
    mkdirSync(dirname(path), { recursive: true });
    const patch = queueCandidate && file === 'desktop/src/state/sidecarPersistence.ts';
    writeFileSync(path, patch ? candidate(bytes.toString()) : bytes, { flag: 'wx' });
    return bytes;
  }
  const stocks = JSON.parse(extract('assets/FilmStocks/StockCatalog.json')).stocks;
  for (const name of modules) extract('desktop/src/shared/' + name + '.ts');
  if (persistence) {
    if (closing) {
      const session = extract('desktop/src/state/session.ts').toString();
      const main = extract('desktop/src/main.tsx').toString();
      function block(s, first, end) {
        const i = s.indexOf(first), j = s.indexOf(end, i + first.length);
        if (i < 0 || j <= i || s.lastIndexOf(first) !== i) throw Error('close source drift');
        return s.slice(i, j);
      }
      const flush = block(session, 'export function flushSave()', 'const journalPath =');
      const prepare = block(session, 'export async function prepareWindowClose()', 'export async function boot()');
      let handler = block(main, 'let checkingClose = false;', '\n  }\n  await boot();');
      if (closing === 'guard') {
        const old = 'if (!await prepareWindowClose())';
        if (!handler.includes(old)) throw Error('close guard drift');
        handler = handler.replace(old, 'if (!await prepareWindowClose() || sidecarPersistence.hasPendingWrites)');
      }
      writeFileSync(join(root, 'close.ts'), `
        export async function attach(deps) {
          const { get, sidecarPersistence, cancelSolve, applyCrop, platform, t, getCurrentWindow } = deps;
          ${flush.replace('export ', '')}
          ${prepare.replace('export ', '')}
          ${handler}
        }`, { flag: 'wx' });
    }
    extract('desktop/src/shared/pair.ts');
    for (const name of ['editorDocument', 'sidecarPersistence']) extract('desktop/src/state/' + name + '.ts');
    // The study supplies one controlled transport. No window, localization or library index.
    writeFileSync(join(root, 'adapter.mjs'), `
      export const transport = {};
      export const platform = () => transport;
      export const notifyLibraryRecipeSaved = (...args) => transport.notify?.(...args);
      export const t = key => key;
    `, { flag: 'wx' });
  }
  for (const lang of ['en', 'zh-Hans']) extract('assets/i18n/' + lang + '.json');
  writeFileSync(join(root, 'package.json'), '{"type":"module"}', { flag: 'wx' });

  // The browser bundler resolves these imports. Fail if a translated UI
  // string is actually requested. The two JSON modules are unchanged.
  const hook = registerHooks({
    resolve(specifier, context, next) {
      if (persistence && context.parentURL?.startsWith(pathToFileURL(join(root, 'desktop/src/state') + sep).href)) {
        const local = file => ({ shortCircuit: true, url: pathToFileURL(join(root, file)).href });
        if (specifier.startsWith('@shared/')) return local('desktop/src/shared/' + specifier.slice(8) + '.ts');
        if (specifier === './editorDocument') return local('desktop/src/state/editorDocument.ts');
        if (['../i18n', '../platform', '../app/libraryActions'].includes(specifier)) return local('adapter.mjs');
      }
      if (specifier === '../i18n') return {
        shortCircuit: true, url: 'data:text/javascript,export function t(){throw Error("unexpected UI")}',
      };
      const result = next(specifier, context);
      if (specifier.endsWith('.json')) return { ...result, importAttributes: { type: 'json' } };
      return result;
    },
  });
  try {
    const api = { catalogRows: stocks };
    for (const name of ['printStyle', 'recipeProjection', 'photoScope', 'sidecar', 'clipboard',
      'stocks', 'params', 'filmEdge', 'whiteBalance', 'adjustments', 'batchUndoPreview']) {
      api[name] = await import(pathToFileURL(join(root, 'desktop/src/shared', name + '.ts')));
    }
    if (persistence) {
      for (const key of ['editorDocument', 'sidecarPersistence']) {
        api[key] = await import(pathToFileURL(join(root, 'desktop/src/state', key + '.ts')));
      }
      api.transport = (await import(pathToFileURL(join(root, 'adapter.mjs')))).transport;
      if (closing) api.close = await import(pathToFileURL(join(root, 'close.ts')));
    }
    return api;
  } finally {
    hook.deregister();
  }
}
