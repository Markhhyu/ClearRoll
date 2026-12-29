// Appended only in the ephemeral M export. Called after the stock test bridge mounts.
import { invoke as r3Invoke } from '@tauri-apps/api/core';
import { getCurrentWindow as r3Window } from '@tauri-apps/api/window';
import { refreshPackCatalog, flushSave, r3Owner } from '../state/session';
import { refreshPackPresets } from '../state/presets';
import { bootPackBorders } from '../state/borders';

async function r3Drive(b, cfg) {
  const send = (event, fields = {}) => r3Invoke('r3_note', { line: JSON.stringify({ event, ...fields }) });
  const check = (ok, why) => { if (!ok) throw new Error(why); };
  const delay = (ms) => new Promise(resolve => setTimeout(resolve, ms));
  const id = 'org.example.white-route';
  const v = letter => letter === 'A' ? '1.0.0' : '2.0.0';
  const { input, folder, seq } = await r3Invoke('r3_args');
  const path = name => input + '/' + name + '.png';
  const pack = packPort();
  const install = letter => pack.install(input + '/' + letter + '.zip', {
    operationId: Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join(''),
    onProgress: () => {},
  });
  async function activate(label) {
    const receipt = await install(label);
    const [list] = await Promise.all([pack.list(), refreshPackCatalog(), refreshPackPresets(), bootPackBorders()]);
    const stock = sessionStore.getState().catalog.stock('custom');
    await send('installed', { label, receipt, list, stock });
    check(receipt.id === id && receipt.version === v(label) && stock?.pack?.version === v(label), 'catalog ' + label);
  }
  function pinned(label) {
    const sc = b.getFullSidecar();
    check(sc.packs?.film?.id === id && sc.packs.film.version === v(label) &&
      sc.params.filmStock === 'custom' && sc.params.printStock === 'kodak_2383' && !sc.noFilm &&
      !sc.params.grainActive && !sc.params.glareActive && sc.params.filmSeed === 948 &&
      (sc.processVersion ?? 1) === 1 && !sessionStore.getState().stalePacks.length, 'pin ' + label);
  }
  async function full(name, before) {
    for (let n = 0; n < 600; n++) {
      const s = sessionStore.getState();
      const f = frameImages.print;
      if (s.lastError) throw new Error(s.lastError);
      const owner = f && r3Owner(f);
      if (s.selection === path(name) && s.engineSession && owner?.sid === s.engineSession &&
          owner.generation === owner.current && s.imageVersion > before && !s.developing &&
          !s.redecoding && s.badge === 'full' && f?.tier === 'full') {
        check(f.width === 1104 && f.height === 72 && f.format === 'rgba16' &&
          f.data.byteLength === 1104 * 72 * 8 && s.view.fit && !s.softProof.enabled, 'incomplete preview');
        return;
      }
      await delay(100);
    }
    throw new Error('no committed full frame ' + name);
  }
  async function open(name, seed = false) {
    const prev = b.getState().imageVersion;
    await send('open', { name, prev, seed });
    await b.openPaths([path(name)]);
    await full(name, prev);
    if (seed) {
      const before = b.getState().imageVersion;
      b.setParams({ grainActive: false, glareActive: false, printGrainAmount: 0, filmSeed: 948 });
      b.selectFilmStock('custom');
      b.selectPrintStock('kodak_2383');
      await full(name, before);
      check(await flushSave(), 'save ' + name);
    }
    pinned(name[0]);
    const saved = await platform().sidecarLoad(path(name));
    check(saved, 'missing saved sidecar');
    await send('pin', { name, sidecar: b.getFullSidecar(), saved, state: b.getState() });
  }
  try {
    const ready = await b.waitForHostReady(60000);
    await send('ready', { cfg, seq, ready });
    check(ready.hello?.api === 'vulkan' && /llvmpipe/i.test(ready.hello.device), 'unexpected renderer');
    await r3Window().setFullscreen(true);
    b.setSettings({ previewLongEdge: 1080, previewGamut: 'srgb' });
    await delay(600);
    if (seq === 'entry') {
      await activate('A');
      let rejected = '';
      try { await install('conflict'); } catch (e) { rejected = String(e); }
      await send('reject', { rejected, list: await pack.list() });
      check(rejected.includes('already installed with different bytes'), 'conflict not blocked');
      await open('A', true);
      await open('A2', true);
      await activate('B');
      pinned('A');
      await open('B', true);
      await open('B2', true);
      await open('A');
      b.selectFilmStock('custom');
      check(await flushSave(), 'reselect flush');
      pinned('A');
      await send('reselect', { state: b.getState(), sidecar: b.getFullSidecar(), saved: await platform().sidecarLoad(path('A')) });
    } else {
      const recipe = { format: 'tiff', bitDepth: 16, colorSpace: 'sRGB', longEdge: 0,
        instantFrame: false, existing: 'addSuffix' };
      const paths = [];
      for (let i = 0; i < seq.length; i++) {
        const label = seq[i];
        const other = seq.slice(0, i).includes(label);
        paths.push(path(label + (other ? '2' : '')));
        await open(label + (other && seq.length === 2 ? '2' : ''));
        const frame = frameImages.print;
        const owner = r3Owner(frame);
        let raw = '';
        for (let offset = 0; offset < frame.data.length; offset += 4096)
          raw += String.fromCharCode(...frame.data.subarray(offset, offset + 4096));
        await send('frame', { i, label, owner, state: b.getState(), sidecar: b.getFullSidecar(),
          file: i + '.rgba', pixels: btoa(raw) });
        const result = await b.exportCurrent({ ...recipe, dir: folder + '/out' + i });
        await send('export', { i, result });
        check(result.kind === 'written', 'interactive TIFF');
      }
      if (paths.length > 1) {
        const result = await b.exportBatch({ ...recipe, dir: folder + '/pool', paths, workers: 2 });
        await send('pool', { paths, result });
        check(result.workers === 2 && result.items.every(x => x.outcome.kind === 'written'), 'pool route');
      }
    }
    check(await flushSave(), 'final flush');
    await send('done');
  } catch (err) {
    await send('failure', { error: String(err), stack: err?.stack, state: b.getState(), sidecar: b.getFullSidecar() });
  } finally {
    await r3Window().close();
  }
}
