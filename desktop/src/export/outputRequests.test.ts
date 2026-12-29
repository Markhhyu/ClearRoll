import { beforeEach, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { createRetouchOp } from '@shared/retouch';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import type * as PlatformModule from '../platform';
import type { ExportEndpoint } from '../ports/exportHost';
import { captureExportFrames, exportFrame, renderProof } from './exporter';
import { OutputSnapshot } from './outputSnapshot';
import { DEFAULT_RECIPES, type ExportRecipe } from './recipes';

const ports = vi.hoisted(() => ({
  proof: vi.fn(), request: vi.fn<ExportEndpoint['request']>(), roots: vi.fn(),
}));
vi.mock('../ports/exportHost', () => ({
  exportHostPort: () => ({ renderProof: ports.proof, endpoint: () => ({ request: ports.request }) }),
}));
vi.mock('../ports/packs', () => ({ packPort: () => ({ profileRoots: ports.roots }) }));
vi.mock('../platform', async original => ({
  ...await original<typeof PlatformModule>(),
  platform: () => ({ ensureDir: async () => {}, pathExists: async () => false, log: () => {} }),
}));

const pin = { id: 'demo.film', version: '1.0.0' };
const catalog = new StockCatalog([
  { id: 'negative', stage: 'filming', use: 'cine', name: 'Negative', type: 'negative', hasPreviewLUT: false, pack: pin },
  { id: 'paper', stage: 'printing', use: 'cine', name: 'Paper', hasPreviewLUT: false },
]);
const methods = ['render_proof', 'export_frame', 'export_cineon'];
const control = { processVersions: [1, 2], tiffOptions: ['lzw', 'preview-page'] };
const roots = ['packs/demo.film/1.0.0/files'];

beforeEach(() => {
  vi.resetAllMocks();
  ports.proof.mockResolvedValue({ proof: { generation: 7 } });
  ports.request.mockImplementation(async (_method, args) => ({
    result: { path: args.path, width: 2400, height: 1600, bytes: 123 }, payload: new Uint8Array(),
  }));
  ports.roots.mockResolvedValue(roots);
});

async function prepare(format: ExportRecipe['format'] = 'jpeg') {
  const recipe = structuredClone(DEFAULT_RECIPES.find(r => r.format === format)!);
  recipe.longEdge = 2400;
  recipe.naming.tokens = ['originalName'];
  const sidecar = structuredClone(newSidecar());
  sidecar.processVersion = format === 'di' ? 1 : 2;
  sidecar.packs = { film: { ...pin } };
  Object.assign(sidecar.params, { filmStock: 'negative', printStock: 'paper', scanFilm: false });
  sidecar.params.filmEdge.active = true;
  sidecar.geometry.quarterTurns = 1;
  sidecar.geometry.crop = { x: 0.1, y: 0.2, width: 0.6, height: 0.7 };
  sidecar.decode = { ...sidecar.decode, whiteBalance: 'Custom', temperature: 6200, tint: 13 };
  sidecar.adjustments.exposure = 0.75;
  sidecar.adjustments.enabled = true;
  sidecar.retouch = [createRetouchOp({
    id: 'spot', seed: 396, strokes: [{ radius: 0.03, points: [[0.2, 0.3]] }],
  })];
  const path = 'photos/A.NEF';
  const [item] = await captureExportFrames([path], {
    path, sidecar, session: 'editor', native: { width: 6000, height: 4000 }, metadata: {},
  }, catalog, ALL_FEATURES, false);
  if (!item || 'error' in item) throw new Error(item?.error ?? 'Missing frame');
  return { frame: item.frame, recipe };
}

// As on the JSON transport, omit object properties set to undefined.
function payload(request: Record<string, unknown>): Record<string, unknown> {
  return JSON.parse(JSON.stringify(request));
}

function readRequests() {
  expect(ports.proof).toHaveBeenCalledOnce();
  expect(ports.request).toHaveBeenCalledOnce();
  const [method, file] = ports.request.mock.calls[0]!;
  if (method === 'cancel') throw new Error('Expected a file request');
  return { proof: payload(ports.proof.mock.calls[0]![0]), method, file: payload(file) };
}

it('holds both endpoints to the confirmed settings while material resolution is pending', async () => {
  const { frame, recipe } = await prepare();
  frame.adjustments.lookLut = { id: 'demo.look', version: '2.0.0', strength: 37 };
  recipe.watermark = { text: 'Sample', size: 0.05, opacity: 0.6, position: 'center' };
  const snapshot = new OutputSnapshot(frame, recipe);
  let resolve!: (value: string[]) => void;
  const pending = new Promise<string[]>(done => { resolve = done; });
  ports.roots.mockReturnValue(pending);
  const preview = renderProof(recipe, frame, catalog, methods, 'srgb', 511.5, 7, control);
  const write = exportFrame(recipe, frame, catalog, methods, { ...control, transport: { request: ports.request } });
  expect(ports.roots).toHaveBeenCalledTimes(2);
  expect(ports.proof).not.toHaveBeenCalled();
  expect(ports.request).not.toHaveBeenCalled();
  frame.path = 'photos/B.NEF';
  frame.packs!.film!.version = '3.0.0';
  frame.decode.temperature = 2000;
  frame.adjustments.lookLut.strength = 0;
  frame.retouch![0]!.strokes[0]!.points[0]![0] = 0.8;
  recipe.watermark.text = 'Changed';
  recipe.colorSpace = 'sRGB';
  recipe.longEdge = 800;
  resolve(roots);
  await preview;
  expect(await write).toMatchObject({ kind: 'written' });
  expect(ports.roots.mock.calls).toEqual([[[pin]], [[pin]]]);
  const { proof, method, file } = readRequests();
  expect(method).toBe('export_frame');
  expect(proof).toMatchObject({ session: 'editor', display: 'srgb', proof_long_edge: 512, generation: 7,
    progress_id: expect.stringMatching(/^proof-/) });
  expect(file).not.toHaveProperty('session');
  expect(file).toMatchObject({ path: 'photos/ClearRoll/A.jpg', quality: 92, overwrite: false,
    progress_id: expect.stringMatching(/^export-/) });
  for (const request of [proof, file]) {
    expect(request).toMatchObject({
      source_path: 'photos/A.NEF', process_version: 2, params: { film_stock: 'negative', print_stock: 'paper' },
      profile_roots: roots, decode: { white_balance: { mode: 'custom', temperature_k: 6200, tint: 13 } },
      adjustments: { exposure: 0.75 }, look_lut: { id: 'demo.look', version: '2.0.0', strength: 37 },
      geometry: { quarterTurns: 0 }, source_geometry: { quarterTurns: 1, crop: { x: 0.1, width: 0.6 } },
      retouch: [{ id: 'spot', seed: 396, strokes: [{ points: [[0.2, 0.3]], radius: 0.03 }] }],
      watermark: { text: 'Sample' }, format: 'jpeg', color_space: 'display-p3', long_edge: 2400,
    });
  }
  expect(snapshot.requestDifferences(proof, method, file)).toEqual([]);
  expect(snapshot.requestDifferences({ ...proof, display: 'display-p3', proof_long_edge: 800 }, method,
    { ...file, path: 'elsewhere.jpg', overwrite: true })).toEqual([]);
});

it('reports only field names for dropped, changed or unexpected shared payloads', async () => {
  const { frame, recipe } = await prepare();
  const snapshot = new OutputSnapshot(frame, recipe);
  await renderProof(recipe, frame, catalog, methods, 'srgb', 320, 7, control);
  await exportFrame(recipe, frame, catalog, methods, control);
  const { proof, method, file } = readRequests();
  expect(snapshot.requestDifferences(proof, method, file)).toEqual([]);
  expect(snapshot.requestDifferences(proof, method, { ...file, tiff_compression: 'lzw', embed_preview: true }))
    .toEqual(['embed_preview', 'tiff_compression']);
  delete file.retouch;
  file.profile_roots = ['another/version'];
  file.new_setting = 1;
  file.quality = 10;
  proof.path = 'unexpected.jpg';
  expect(snapshot.requestDifferences(proof, method, file))
    .toEqual(['new_setting', 'path', 'profile_roots', 'quality', 'retouch']);
});

it('detects manual filters cleared in both requests after confirmation', async () => {
  const { frame, recipe } = await prepare();
  frame.params.yFilterShift = 0.65;
  frame.params.mFilterShift = -0.35;
  const confirmed = new OutputSnapshot(frame, recipe);
  frame.params.yFilterShift = 0;
  frame.params.mFilterShift = 0;
  const refreshed = new OutputSnapshot(frame, recipe);
  await renderProof(recipe, frame, catalog, methods, 'srgb', 320, 7, control);
  await exportFrame(recipe, frame, catalog, methods, control);
  const { proof, method, file } = readRequests();
  expect(proof.params).toMatchObject({ y_filter_shift: 0, m_filter_shift: 0 });
  expect(file.params).toEqual(proof.params);
  expect(confirmed.requestDifferences(proof, method, file)).toEqual(['params']);
  expect(refreshed.requestDifferences(proof, method, file)).toEqual([]);
});

it('catches two matching TIFF requests for the wrong photo, version, stock and output target', async () => {
  const { frame, recipe } = await prepare('tiff');
  recipe.tiffCompression = 'lzw';
  recipe.embedsPreview = true;
  const snapshot = new OutputSnapshot(frame, recipe);
  await renderProof(recipe, frame, catalog, methods, 'display-p3', 640, 7, control);
  await exportFrame(recipe, frame, catalog, methods, control);
  const { proof, method, file } = readRequests();
  expect(file).toMatchObject({ format: 'tiff16', tiff_compression: 'lzw', embed_preview: true });
  expect(snapshot.requestDifferences(proof, method, file)).toEqual([]);
  expect(snapshot.requestDifferences(proof, method, { ...file, quality: 92 })).toEqual(['quality']);
  for (const request of [proof, file]) {
    Object.assign(request, { source_path: 'photos/B.NEF', process_version: 1, format: 'tiff8',
      color_space: 'sRGB', long_edge: 900 });
    (request.params as Record<string, unknown>).film_stock = 'other';
  }
  expect(snapshot.requestDifferences(proof, method, file))
    .toEqual(['color_space', 'format', 'long_edge', 'params', 'process_version', 'source_path']);
});

it('matches a Cineon proof to the dedicated file method only, at native size', async () => {
  const { frame, recipe } = await prepare('di');
  const snapshot = new OutputSnapshot(frame, recipe);
  await renderProof(recipe, frame, catalog, methods, 'srgb', 640, 7, control);
  await exportFrame(recipe, frame, catalog, methods, control);
  const { proof, method, file } = readRequests();
  expect(method).toBe('export_cineon');
  expect(proof).toMatchObject({ format: 'di', long_edge: 0 });
  expect(file).toMatchObject({ format: 'tiff16', long_edge: 0, tiff_compression: 'none' });
  expect(snapshot.requestDifferences(proof, method, file)).toEqual([]);
  expect(snapshot.requestDifferences(proof, 'export_frame', file)).toEqual(['method']);
});
