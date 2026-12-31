// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, expect, it, vi } from 'vitest';
import type { FinishedPhoto, ProjectCollection } from '@shared/creativeProject';
import { PostDesk } from './PostDesk';

const api = vi.hoisted(() => ({ status: vi.fn(), save: vi.fn(), mark: vi.fn(), preview: vi.fn() }));
vi.mock('../ports/catalog', () => ({ catalogPort: () => ({ outputStatus: api.status }) }));
vi.mock('../state/library', () => ({
  previewOutput: api.preview, savePostDrafts: api.save, savePublication: api.mark,
}));
vi.mock('../state/session', () => ({ useSession: () => ({}) }));
vi.mock('../platform', () => ({ baseName: (path: string) => path.split('/').at(-1) }));

afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

function setup(initial: string) {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const outputs: FinishedPhoto[] = [...'CAB'].map((letter, i) => ({
    path: '/' + letter + '.png', source: '/' + letter + '.dng', exportedAt: 10 + i, contentSha256: letter.toLowerCase().repeat(64),
    width: 64, height: 64, grade: { id: 'original', name: '', film: null, paper: null },
  }));
  const refs = (order: string) => [...order].map(k => {
    const { path, exportedAt } = outputs.find(o => o.path === '/' + k + '.png')!;
    return { path, exportedAt };
  });
  const collection: ProjectCollection = {
    id: 'P', name: 'P', createdAt: 1, paths: outputs.map(o => o.source),
    project: { brief: '', shots: [], outputs, drafts: { rednote: {
      title: 'Portrait', body: '', detail: '', tags: '', activity: '', mood: 'light', media: refs(initial),
    } } },
  };
  api.preview.mockResolvedValue(null);

  const div = document.createElement('div');
  const root = createRoot(div);
  const items = () => [...div.querySelectorAll('[data-testid=post-item]')];
  const order = () => items().map(el => el.querySelector('button')!.title[1]).join('');
  const button = (id: string) => div.querySelector<HTMLButtonElement>('[data-testid=' + id + ']')!;
  return { root, div, items, order, button, outputs, refs, collection };
}

it.each([
  ['BAC', 'drop', 'BA'],
  ['BA', 'add', 'BAC'],
  ['BAC', 'move', 'BCA'],
  ['ABC', 'move', 'CBA'],
  ['ABC', 'drop', 'AB'],
  ['BCA', 'drop', 'BC'],
])('keeps unavailable B in place in %s on %s, restoring %s only after review', async (initial, edit, expected) => {
  const { root, div, items, order, button, outputs, refs, collection } = setup(initial);
  api.status.mockResolvedValue(['matched', 'matched', 'changed']);
  try {
    await act(async () => root.render(<PostDesk collection={collection} dirty={false} onDirty={() => {}} />));
    expect(order()).toBe(initial.replace('B', ''));
    if (edit === 'add') {
      const select = div.querySelector<HTMLSelectElement>('[data-testid=post-file]')!;
      select.value = '/C.png';
      await act(async () => { select.dispatchEvent(new Event('change', { bubbles: true })); });
      await act(async () => button('post-add').click());
    } else {
      const controls = items().at(-1)!.querySelectorAll('button');
      await act(async () => controls[edit === 'drop' ? 3 : 1]!.click());
    }
    expect(order()).toBe(expected.replace('B', ''));
    expect(api.save).not.toHaveBeenCalled();
    api.save.mockResolvedValue(true);
    await act(async () => button('post-save').click());
    expect(api.save).toHaveBeenCalledWith('P', { rednote: { ...collection.project.drafts!.rednote, media: refs(expected) } },
      outputs.slice(0, 2));
    api.status.mockResolvedValue(['matched', 'matched', 'matched']);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(order()).toBe(expected);
    api.status.mockResolvedValue(['matched', 'matched', 'unknown']);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(order()).toBe(expected.replace('B', ''));
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.mark).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});

it('does not move an old reference when the same path is added with a new receipt during editing', async () => {
  const { root, div, items, order, button, outputs, collection } = setup('BAC');
  api.status.mockResolvedValue(['matched', 'matched', 'matched']);
  const show = (c: ProjectCollection) => act(async () => root.render(<PostDesk collection={c} dirty onDirty={() => {}} />));
  try {
    await show(collection);
    expect(order()).toBe('BAC');
    // Keep the local draft while the catalogue gets a new receipt for B.
    const updated = outputs.map(o => o.path === '/B.png' ? { ...o, exportedAt: 99, contentSha256: 'd'.repeat(64) } : o);
    await show({ ...collection, project: { ...collection.project, outputs: updated, drafts: {} } });
    expect(order()).toBe('AC');
    const select = div.querySelector<HTMLSelectElement>('[data-testid=post-file]')!;
    select.value = '/B.png';
    await act(async () => { select.dispatchEvent(new Event('change', { bubbles: true })); });
    await act(async () => button('post-add').click());
    expect(order()).toBe('ACB');
    await act(async () => items().at(-1)!.querySelectorAll('button')[1]!.click());
    expect(order()).toBe('ABC');
    expect(api.save).not.toHaveBeenCalled();
    expect(api.mark).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});
