import { afterEach, expect, it, vi } from 'vitest';
import { decodeSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import { packPort } from '../ports/packs';
import type { EditSnapshot } from './editSnapshot';
import { sidecarContent } from './sidecarPersistence';
import { inspectStyles } from './styleReview';

const a = '/roll/A.jpg', c = '/roll/C.jpg';
const film = 'kodak_vision3_50d', left = 'kodak_2383', right = 'kodak_2393';
const stocks = new StockCatalog([film, left, right].map((id, i) => ({
  id, name: id, stage: i === 0 ? 'filming' : 'printing',
  type: i === 0 ? 'negative' : 'paper', use: 'cine', hasPreviewLUT: false,
})));
const print = { id: 'custom', version: '7' };
const paperCatalog = (paper: string) => new StockCatalog(stocks.stocks.map(s => s.id === paper ? { ...s, pack: print } : s));

function fixture(paper?: string) {
  const saved = (stock: string) => ({
    params: { autoExposure: false, filmStock: film, printStock: stock, printBrightnessStops: stock === right ? .75 : 0 },
    ...(stock === paper && { packs: { print } }),
  });
  const raw = saved(right), target = saved(left);
  const load = async (path: string): Promise<EditSnapshot> =>
    ({ raw: path === a ? raw : target, token: { stamp: path === a ? 'one' : 'two' } });
  const image = { width: 1, height: 1, data: new Uint8Array(4), colorSpace: 'sRGB', tier: 'full' as const, ms: 0, reprinted: true };
  const source = { path: a, image, recipe: decodeSidecar({ ...raw, _spkRevision: { stamp: 'one' } }),
    baseline: sidecarContent(raw), draft: false };
  const live = { path: a, recipe: source.recipe, baseline: source.baseline };
  const compare = (read = load, active = () => true) => inspectStyles(source, [c], [1, 2], live,
    read, active, paper ? paperCatalog(paper) : stocks);
  return { raw, target, load, source, live, compare };
}

afterEach(() => { vi.restoreAllMocks(); });

it('only returns display fields and rechecks the stored C before the exact A revision', async () => {
  const { load, compare, raw, target } = fixture();
  const before = structuredClone([raw, target]);
  const read = vi.fn(load);
  expect(await compare(read)).toEqual([{ path: c, result: 'print', comparison: {
    version: 1,
    before: { film: { id: film }, paper: { id: left }, stops: 0 },
    after: { film: { id: film }, paper: { id: right }, stops: .75 },
    kept: { baseline: 0, compensation: 0, exposure: 0, temperature: decodeSidecar({}).decode.temperature },
  } }]);
  expect(read.mock.calls.map(call => call[0])).toEqual([a, c, c, a]);
  expect([raw, target]).toEqual(before);
});

it.each([a, c])('drops late replies after a revision-only change to %s', async path => {
  const { load, compare } = fixture();
  let reads = 0;
  expect(await compare(async p => ({
    ...await load(p), ...(p === path && ++reads === 2 && { token: { stamp: 'replaced' } }),
  }))).toBeNull();
});

it('accepts only the pinned in-flight save and refuses a stale or unsaved target', async () => {
  const { load, source, live, compare, target } = fixture();
  const draft = { ...source, draft: true, draftReceipt: { stamp: 'saved' } };
  const submit = (stamp: string) => inspectStyles(draft, [c], [1, 2], live,
    async p => ({ ...await load(p), ...(p === a && { token: { stamp } }) }), () => true, stocks);
  expect(await submit('saved')).toMatchObject([{ comparison: { version: 1 } }]);
  expect(await submit('one')).toBeNull();
  expect(await submit('changed-back')).toBeNull();
  expect(await compare(async p => p === c ? { raw: null, token: { stamp: 'empty' } } : load(p)))
    .toMatchObject([{ comparison: { issue: 'unsaved' } }]);
  const pending = { path: c, baseline: sidecarContent(target),
    recipe: decodeSidecar({ ...target, adjustments: { exposure: 1 }, _spkRevision: { stamp: 'two' } }) };
  expect(await inspectStyles(source, [c], [1, 2], pending, load, () => true, stocks))
    .toMatchObject([{ comparison: { issue: 'unsaved' } }]);
});

it.each([left, right])('requires the installed profile in its exact role for %s', async paper => {
  const { compare, load } = fixture(paper);
  const roots = vi.spyOn(packPort(), 'profileRoots');
  roots.mockResolvedValueOnce([]).mockRejectedValueOnce(Error('unavailable')).mockResolvedValue(['installed']);
  for (let i = 0; i < 2; i++) expect(await compare()).toMatchObject([{ comparison: { issue: 'material' } }]);
  expect(await compare()).toMatchObject([{ comparison: { version: 1 } }]);
  expect(roots).toHaveBeenCalledTimes(3);
  for (const call of roots.mock.calls) expect(call).toEqual([[print], { stock: paper, stage: 'printing' }]);
  let active = true;
  roots.mockImplementationOnce(async () => { active = false; return ['installed']; });
  const read = vi.fn(load);
  expect(await compare(read, () => active)).toBeNull();
  expect(read.mock.calls.map(args => args[0])).toEqual([a, c]);
});

it('does not resolve external profiles when every target was rejected', async () => {
  const { compare, load } = fixture(right);
  const roots = vi.spyOn(packPort(), 'profileRoots');
  expect(await compare(async p => p === c ? { raw: { processVersion: 99 }, token: 'bad' } : load(p)))
    .toEqual([{ path: c, result: 'unavailable' }]);
  expect(roots).not.toHaveBeenCalled();
});
