import { createHash } from 'node:crypto';
// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar, encodeSidecar } from '@shared/sidecar';
import { EMPTY_CATALOG } from '@shared/stocks';
import { registerPackPaperStyles } from '@shared/instantFrame';
import type * as CollageModule from './collage';
import { CollageDialog } from './CollageDialog';

const fake = vi.hoisted(() => ({ state: {}, pickSave: vi.fn(), saveImage: vi.fn(), saveProjectOutputs: vi.fn(), sidecarLoad: vi.fn(), renderProof: vi.fn(), drawCollage: vi.fn() }));
vi.mock('../state/session', () => ({
  sessionStore: { getState: () => fake.state },
  useSession: (select: (state: unknown) => unknown) => select(fake.state),
}));
vi.mock('../state/library', () => ({ saveProjectOutputs: fake.saveProjectOutputs }));
vi.mock('../platform', () => ({
  platform: () => ({ pickSave: fake.pickSave, saveImage: fake.saveImage, sidecarLoad: fake.sidecarLoad, log() {} }),
}));
vi.mock('../ports/exportHost', () => ({
  exportHostPort: () => ({
    renderProof: fake.renderProof,
    probe: () => ({ width: 20, height: 20, metadata: {} }),
  }),
}));
vi.mock('./collage', async (original) => ({
  ...await original<typeof CollageModule>(), drawCollage: fake.drawCollage,
}));

const savedPath = 'D:/pictures/saved.ARW';
const currentPath = 'D:/pictures/current.ARW';
function instantSidecar(border: string) {
  const sidecar = structuredClone(newSidecar());
  sidecar.params.filmStock = 'polaroid_600';
  sidecar.border = border;
  return sidecar;
}
let root: Root;

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  vi.stubGlobal('ImageData', class {});
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ putImageData() {} } as unknown as CanvasRenderingContext2D);
  fake.renderProof.mockResolvedValue({ width: 1, height: 1, data: new Uint8Array(4), format: 'rgba8' });
  fake.state = { selection: currentPath, engineSession: 'live', nativeSize: { width: 20, height: 20 }, metadata: null,
    sidecar: instantSidecar('black'), catalog: EMPTY_CATALOG, gate: ALL_FEATURES,
    hello: { methods: ['render_proof'], frame_options: ['instant-card', 'instant-paper'] } };
  fake.sidecarLoad.mockResolvedValue(encodeSidecar(instantSidecar('copper')));
  const container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  registerPackPaperStyles([]);
});
async function openCollage() {
  await act(async () => root.render(<CollageDialog frames={[currentPath, savedPath]} onClose={() => {}} />));
}

it('distinguishes a saved collage from an unconfirmed project update', async () => {
  fake.pickSave.mockResolvedValueOnce('/out/collage.jpg');
  fake.saveProjectOutputs.mockResolvedValueOnce('unconfirmed');
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((callback) => {
    callback(new Blob(['jpeg']));
  });
  await openCollage();
  await act(async () => document.querySelector<HTMLButtonElement>('[data-testid=collage-save]')!.click());
  await act(async () => { await vi.waitFor(() => expect(fake.saveProjectOutputs).toHaveBeenCalledOnce()); });
  const outputs = fake.saveProjectOutputs.mock.calls[0]![0];
  expect(outputs).toHaveLength(2);
  for (const output of outputs) expect(output.contentSha256).toBe(createHash('sha256').update('jpeg').digest('hex'));
  expect(document.body.textContent).toContain('Saved /out/collage.jpg');
  expect(document.body.textContent).toContain('Project update unconfirmed');
  expect(fake.saveImage).toHaveBeenCalledOnce();
  expect(fake.saveProjectOutputs).toHaveBeenCalledOnce();
});

it('renders selected and offline frames with their own paper, not a global choice', async () => {
  await openCollage();
  expect(fake.sidecarLoad.mock.calls).toEqual([[savedPath]]);
  expect(fake.renderProof.mock.calls.map(([request]) => request.instant_frame.paper)).toEqual(['black', 'copper']);
  expect(document.querySelector<HTMLButtonElement>('[data-testid=collage-save]')?.disabled).toBe(false);
});

it('renders a mixed collage when the engine supports both versions', async () => {
  fake.state = { ...fake.state, hello: { methods: ['render_proof'], process_versions: [1, 2],
    frame_options: ['instant-card', 'instant-paper'] } };
  fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...instantSidecar('copper'), processVersion: 2 }));
  await openCollage();
  expect(fake.renderProof.mock.calls.map(([request]) => request.process_version)).toEqual([1, 2]);
  expect(document.querySelector<HTMLButtonElement>('[data-testid=collage-save]')?.disabled).toBe(false);
});

it('blocks a partial collage if an offline photo needs an unavailable process', async () => {
  fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...instantSidecar('copper'), processVersion: 2 }));
  await openCollage();
  expect(fake.renderProof).toHaveBeenCalledTimes(1);
  expect(document.body.textContent).toMatch(/process version/i);
  expect(document.querySelector<HTMLButtonElement>('[data-testid=collage-save]')?.disabled).toBe(true);
});

it('does not make a saveable collage with a substituted or silently skipped border', async () => {
  const pinned = { id: 'org.example.card', version: '1.0.0' };
  fake.sidecarLoad.mockResolvedValue(encodeSidecar({
    ...instantSidecar('custom-card'), packs: { border: pinned },
  }));
  await openCollage();
  expect(fake.renderProof).toHaveBeenCalledTimes(1);
  expect(document.body.textContent).toContain(`${pinned.id} ${pinned.version}`);
  expect(document.querySelector<HTMLButtonElement>('[data-testid=collage-save]')?.disabled).toBe(true);
});
