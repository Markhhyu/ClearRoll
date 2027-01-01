// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, expect, it, vi } from 'vitest';
import type { FinishedPhoto, ProjectCollection } from '@shared/creativeProject';
import { PostDesk } from './PostDesk';

const api = vi.hoisted(() => ({
  status: vi.fn(), save: vi.fn(), mark: vi.fn(), reload: vi.fn(), preview: vi.fn(),
}));
vi.mock('../ports/catalog', () => ({ catalogPort: () => ({ outputStatus: api.status }) }));
vi.mock('../state/library', () => ({
  previewOutput: api.preview, savePostDrafts: api.save, savePublication: api.mark, reloadPostDrafts: api.reload,
}));
vi.mock('../state/session', () => ({ useSession: () => ({}) }));
vi.mock('../platform', () => ({ baseName: (path: string) => path.split('/').at(-1) }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('keeps a rejected cover in its slot until the new receipt is previewed, chosen and saved separately', async () => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('ImageData', class {});
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ putImageData: vi.fn() } as unknown as CanvasRenderingContext2D);
  const outputs: FinishedPhoto[] = [...'ABC'].map((letter, i) => ({
    path: '/' + letter + '.png', source: '/' + letter + '.dng', exportedAt: 10 + i, contentSha256: letter.toLowerCase().repeat(64),
    width: 64, height: 64, grade: { id: 'original', name: '', film: null, paper: null },
  }));
  const refs = outputs.map(({ path, exportedAt }) => ({ path, exportedAt }));
  const collection: ProjectCollection = {
    id: 'P', name: 'P', createdAt: 1, paths: outputs.map(o => o.source),
    project: { brief: '', shots: [], outputs, drafts: { rednote: {
      title: 'Portrait', body: 'Caption', detail: '', tags: '', activity: '', mood: 'light', media: refs,
    } } },
  };
  const hostImage = { data: new Uint8Array(4), width: 1, height: 1 };
  api.preview.mockResolvedValue(hostImage);
  api.status.mockResolvedValue(['matched', 'matched', 'matched']);
  api.save.mockResolvedValue(false);
  const div = document.createElement('div');
  const root = createRoot(div);
  const el = (id: string) => div.querySelector<HTMLButtonElement>('[data-testid=post-' + id + ']');
  const show = (c: ProjectCollection) => act(async () => root.render(<PostDesk collection={c} dirty onDirty={() => {}} />));
  const click = (id: string) => act(async () => el(id)!.click());
  try {
    await show(collection);
    await act(async () => el('item')!.querySelectorAll('button')[2]!.click());
    api.status.mockResolvedValue(['matched', 'unknown', 'matched']);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(el('held-order')!.firstElementChild!.textContent).toContain('B.png');
    expect(el('item')).toBeNull();
    expect(api.save).not.toHaveBeenCalled();
    await click('save');
    expect(el('held-order')!.firstElementChild!.textContent).toContain('B.png');
    expect(el('mark')!.disabled).toBe(true);
    expect(el('mark-all')).toBeNull();
    expect(el('accept')).toBeNull();
    api.reload.mockResolvedValue(api.save.mock.calls[0]![1]);
    await click('reload');
    const updated = outputs.map(o => o.path === '/B.png' ? { ...o, exportedAt: 23, contentSha256: 'e'.repeat(64) } : o);
    api.status.mockResolvedValue(['matched', 'matched', 'matched']);
    api.preview.mockResolvedValue(null);
    await show({ ...collection, project: { ...collection.project, outputs: updated } });
    expect(el('save')!.disabled).toBe(true);
    expect(el('accept')).toBeNull();
    api.preview.mockResolvedValue(hostImage);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(el('preview')!.getAttribute('aria-label')).toBe('B.png');
    await click('accept');
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.mark).not.toHaveBeenCalled();
    expect(el('save')!.disabled).toBe(false);
    await click('save');
    expect(api.save.mock.calls[1]![1].rednote).toMatchObject({
      body: 'Caption', media: [{ path: '/B.png', exportedAt: 23 }, refs[0], refs[2]],
    });
  } finally {
    await act(async () => root.unmount());
  }
});

it('shows the stored text separately and never treats reviewing it as a save', async () => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const draft = { title: 'In progress', body: 'Local', tags: '', activity: '', detail: '', mood: 'light' as const, media: [] };
  const collection: ProjectCollection = {
    id: 'P', name: 'P', createdAt: 1, paths: [],
    project: { brief: '', shots: [], outputs: [], drafts: { rednote: draft } },
  };
  const remote = (revision: number) => ({ revision, channels: ['rednote'],
    saved: { rednote: { ...draft, body: 'Saved text ' + revision, detail: 'Private notes' } } });
  api.save.mockReset().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
  api.reload.mockReset().mockImplementation(async (_id, local, { accepted, inspect }) => {
    if (accepted?.revision === 2) return local;
    inspect(remote(accepted ? 2 : 1));
    return null;
  });
  const div = document.createElement('div');
  const root = createRoot(div);
  const el = (id: string) => div.querySelector<HTMLButtonElement>('[data-testid=post-' + id + ']');
  const click = (id: string) => act(async () => el(id)!.click());
  try {
    await act(async () => root.render(<PostDesk collection={collection} dirty onDirty={() => {}} />));
    await click('save');
    await click('reload');
    expect(el('save')!.disabled).toBe(true);
    expect(el('conflict')!.textContent).toContain('Saved text 1');
    await click('keep');
    expect(el('save')!.disabled).toBe(true);
    expect(el('conflict')!.textContent).toContain('Saved text 2');
    expect(el('body')!.value).toBe('Local');
    await click('keep');
    expect(el('conflict')).toBeNull();
    expect(api.save).toHaveBeenCalledTimes(1);
    await click('save');
    expect(api.save.mock.calls[1]![1]).toEqual({ rednote: draft });
  } finally {
    await act(async () => root.unmount());
  }
});
