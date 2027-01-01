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
  vi.restoreAllMocks();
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
  const held = () => [...div.querySelectorAll<HTMLElement>('[data-testid=post-held-order] small')].map(el => el.title);
  const add = async (name: string) => {
    const select = div.querySelector<HTMLSelectElement>('[data-testid=post-file]')!;
    select.value = '/' + name + '.png';
    await act(async () => { select.dispatchEvent(new Event('change', { bubbles: true })); });
    await act(async () => button('post-add').click());
  };
  function Editor({ project }: { project: ProjectCollection }) {
    const [dirty, onDirty] = React.useState(false);
    return <PostDesk collection={project} dirty={dirty} onDirty={onDirty} />;
  }
  const show = (project: ProjectCollection) => act(async () => root.render(<Editor project={project} />));
  return { root, add, held, items, order, button, outputs, refs, collection, show };
}

it.each([
  ['BAC', 'drop', 'BA'],
  ['BA', 'add', 'BAC'],
  ['BAC', 'move', 'BCA'],
  ['ABC', 'move', 'CBA'],
  ['ABC', 'drop', 'AB'],
  ['BCA', 'drop', 'BC'],
])('keeps unavailable B in place in %s on %s, restoring %s only after review', async (initial, edit, expected) => {
  const { root, add, items, order, button, outputs, refs, collection, show } = setup(initial);
  api.status.mockResolvedValue(['matched', 'matched', 'changed']);
  try {
    await show(collection);
    expect(order()).toBe(initial.replace('B', ''));
    if (edit === 'add') {
      await add('C');
    } else {
      const controls = items().at(-1)!.querySelectorAll('button');
      await act(async () => controls[edit === 'drop' ? 3 : 1]!.click());
    }
    expect(order()).toBe(expected.replace('B', ''));
    expect(api.save).not.toHaveBeenCalled();
    api.save.mockResolvedValue(true);
    await act(async () => button('post-save').click());
    expect(api.save).toHaveBeenCalledWith('P', { rednote: { ...collection.project.drafts!.rednote, media: refs(expected) } },
      outputs.slice(0, 2), expect.any(Function));
    await show({ ...collection, project: { ...collection.project, drafts: api.save.mock.calls[0]![1] } });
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

it('holds the full draft if a newly added photo disappears while the original cover returns', async () => {
  const { root, add, held, order, button, collection, show } = setup('BA');
  api.status.mockResolvedValue(['matched', 'matched', 'changed']);
  try {
    await show(collection);
    await add('C');
    expect(order()).toBe('AC');
    api.status.mockResolvedValue(['unknown', 'matched', 'matched']);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(held()).toEqual(['/B.png', '/A.png', '/C.png']);
    expect(button('post-mark').disabled).toBe(true);
    api.status.mockResolvedValue(['matched', 'matched', 'matched']);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(order()).toBe('BAC');
    expect(api.save).not.toHaveBeenCalled();
    expect(api.mark).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});

it('requires preview and confirmation before reordering a replacement, without duplicating the old cover', async () => {
  const { root, add, held, items, order, button, outputs, refs, collection, show } = setup('ABC');
  vi.stubGlobal('ImageData', class {});
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ putImageData: vi.fn() } as unknown as CanvasRenderingContext2D);
  api.status.mockResolvedValue(['matched', 'matched', 'matched']);
  try {
    await show(collection);
    await act(async () => items()[1]!.querySelectorAll('button')[1]!.click());
    expect(order()).toBe('BAC');
    // Keep the local draft while the catalogue gets a new receipt for B.
    const updated = outputs.map(o => o.path === '/B.png' ? { ...o, exportedAt: 99, contentSha256: 'd'.repeat(64) } : o);
    await show({ ...collection, project: { ...collection.project, outputs: updated, drafts: {} } });
    expect(held()).toEqual(['/B.png', '/A.png', '/C.png']);
    for (const id of ['post-save', 'post-add', 'post-mark']) expect(button(id).disabled).toBe(true);
    expect(button('post-accept')).toBeNull();
    api.preview.mockResolvedValue({ data: new Uint8Array(4), width: 1, height: 1 });
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(button('post-preview').getAttribute('aria-label')).toBe('B.png');
    expect(button('post-save').disabled).toBe(true);
    await act(async () => button('post-accept').click());
    expect(order()).toBe('BAC');
    await act(async () => items()[0]!.querySelectorAll('button')[3]!.click());
    expect(order()).toBe('AC');
    await add('B');
    expect(order()).toBe('ACB');
    await act(async () => items().at(-1)!.querySelectorAll('button')[1]!.click());
    expect(order()).toBe('ABC');
    expect(api.save).not.toHaveBeenCalled();
    expect(api.mark).not.toHaveBeenCalled();
    api.save.mockResolvedValue(true);
    await act(async () => button('post-save').click());
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.save.mock.calls[0]![1].rednote.media).toEqual([...refs('A'), { path: '/B.png', exportedAt: 99 }, ...refs('C')]);
  } finally {
    await act(async () => root.unmount());
  }
});
