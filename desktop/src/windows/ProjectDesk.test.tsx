// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { FinishedPhoto } from '@shared/creativeProject';
import { ProjectDesk } from './ProjectDesk';

const api = vi.hoisted(() => ({
  status: vi.fn(), pathExists: vi.fn(), reveal: vi.fn(), sidecarLoad: vi.fn(), remove: vi.fn(), hold: vi.fn(),
}));
vi.mock('../ports/catalog', () => ({ catalogPort: () => ({ outputStatus: api.status }) }));
vi.mock('../platform', () => ({ platform: () => api, baseName: (path: string) => path.split('/').at(-1) }));
vi.mock('../state/library', () => ({
  useLibrary: (select: (s: typeof library) => unknown) => select(library),
  removeSelectionFromCollection: api.remove, holdProjectForm: api.hold,
}));
vi.mock('../state/session', () => ({
  useSession: (select: (s: unknown) => unknown) => select({ selection: null, catalog: { stock: () => null } }),
}));
vi.mock('./PostDesk', () => ({ publicationLabel: () => 'Publication' }));
vi.mock('./SampleDesk', () => ({ LinkedReferences: () => null }));
vi.mock('./PlanFiles', () => ({ PlanFiles: () => null }));

const a = 'd:/one/001.raw', b = 'd:/two/001.raw';
const first = 'D:/web/print.jpg', second = 'D:/album/print.jpg';
function receipt(source: string, path: string, exportedAt: number): FinishedPhoto {
  return { source, path, exportedAt, contentSha256: 'a'.repeat(64), width: 1200, height: 800,
    grade: { id: 'one', name: 'Morning', film: null, paper: null } };
}
const project = { brief: '', shots: [{ id: 'shot', title: 'Portrait', paths: [a, b] }], outputs: [] as FinishedPhoto[] };
const library = {
  catalog: { collections: [{ id: 'plan', name: 'Test', paths: [a, b], project }],
    entries: [a, b].map(path => ({ path, name: '001.raw' })) },
  thumbs: { [a]: 'thumb-a', [b]: 'thumb-b' }, selection: [a],
};
let root: Root;
const buttons = (id: string) => [...document.querySelectorAll<HTMLButtonElement>('[data-testid="' + id + '"]')];
const sources = () => buttons('project-source');
const outputs = () => buttons('project-output');
const check = () => buttons('project-check');
const click = async (button: HTMLButtonElement) => act(async () => { button.click(); });
async function render(...items: FinishedPhoto[]) {
  project.outputs = items;
  await act(async () => root.render(<ProjectDesk initial="plan" onClose={() => {}} />));
}
function pendingCheck() {
  let resolve!: (value: boolean) => void;
  api.pathExists.mockReturnValueOnce(new Promise<boolean>(done => { resolve = done; }));
  return (value: boolean) => act(async () => { resolve(value); });
}
beforeEach(() => {
  vi.resetAllMocks();
  api.status.mockImplementation(async (_id: string, files: unknown[]) => files.map(() => 'matched'));
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  api.pathExists.mockResolvedValue(true);
  api.sidecarLoad.mockResolvedValue(null);
  root = createRoot(document.createElement('div'));
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.unstubAllGlobals();
});

it('keeps same-name paths visible and checks only the requested path without opening or editing anything', async () => {
  await render(receipt(a, first, 2), receipt(a, second, 1));
  expect(sources().map(row => row.textContent)).toEqual([expect.stringContaining(a), expect.stringContaining(b)]);
  expect(outputs().map(row => row.textContent)).toEqual([expect.stringContaining(first), expect.stringContaining(second)]);
  expect(api.pathExists).not.toHaveBeenCalled();
  await click(check()[1]!);
  expect(api.pathExists).toHaveBeenCalledExactlyOnceWith(second);
  expect(document.querySelector('[role=status]')?.textContent).toContain('Path found');
  expect(api.reveal).not.toHaveBeenCalled();
  expect(api.remove).not.toHaveBeenCalled();
});

it('keeps failures on the right row when two checks finish out of order, and separates folder errors', async () => {
  await render(receipt(a, first, 2), receipt(a, second, 1));
  const finish = pendingCheck();
  await click(outputs()[0]!);
  expect(outputs()[0]!.disabled).toBe(true);
  expect(check()[0]!.disabled).toBe(true);
  api.reveal.mockRejectedValueOnce(new Error('folder unavailable'));
  await click(outputs()[1]!);
  await finish(false);
  const rows = [...document.querySelectorAll('.project-output-item')];
  expect(rows[0]?.textContent).toContain('Could not confirm');
  expect(rows[1]?.textContent).toContain('Could not show');
  expect(api.reveal).toHaveBeenCalledExactlyOnceWith(second);
  await click(check()[1]!);
  expect(rows[1]?.textContent).toContain('Path found');
  expect(rows[0]?.textContent).toContain('Could not confirm');
  api.pathExists.mockRejectedValueOnce(new Error('offline'));
  await click(outputs()[1]!);
  expect(rows[1]?.textContent).toContain('Could not confirm');
  expect(api.reveal).toHaveBeenCalledOnce();
});

it.each(['source', 'replacement', 'filter', 'close'])('ignores a late positive check after %s', async change => {
  const photo = receipt(a, first, 2);
  await render(photo, receipt(b, second, 1));
  const finish = pendingCheck();
  await click(outputs()[0]!);
  if (change === 'source') await click(sources()[1]!);
  if (change === 'replacement') await render({ ...photo, exportedAt: 3 });
  if (change === 'filter') await search('album');
  if (change === 'close') await act(async () => root.render(null));
  await finish(true);
  expect(api.reveal).not.toHaveBeenCalled();
  expect(document.querySelector('[role=status]')?.textContent ?? '').toBe('');
});

it('rejects a superseded source link before filtering but keeps all sources of the same collage', async () => {
  const newest = receipt(b, first, 11);
  const stale = { ...receipt(a, first, 10), publishedOn: ['rednote' as const] };
  await render(newest, stale);
  expect(outputs()).toHaveLength(0);
  expect(sources()[0]!.textContent).not.toContain('Exports');
  await publication('published');
  expect(sources()).toHaveLength(0);
  await publication('');
  await render(newest, receipt(a, first.toLowerCase(), 11));
  expect(outputs()).toHaveLength(0);
  await render(newest, receipt(a, first, 11));
  expect(outputs()).toHaveLength(1);
  await click(sources()[1]!);
  expect(outputs()).toHaveLength(1);
  expect(document.querySelector('.project-board h3')?.textContent).toContain('Exports · 1');
  expect(api.pathExists).not.toHaveBeenCalled();
});

async function publication(value: string) {
  const menu = document.querySelector<HTMLSelectElement>('[data-testid=project-publication-filter]')!;
  await act(async () => { menu.value = value; menu.dispatchEvent(new Event('change', { bubbles: true })); });
}
async function search(value: string) {
  const input = document.querySelector<HTMLInputElement>('.project-board input[type=search]')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

it('matches output paths and counts within the publication filter while retaining original searches', async () => {
  await render({ ...receipt(a, first, 2), publishedOn: ['rednote'] }, receipt(a, second, 1));
  await search('ALBUM');
  expect(sources()[0]!.textContent).toContain('Exports · 1');
  expect(outputs().map(row => row.title)).toEqual([second]);
  await publication('rednote');
  expect(sources()).toHaveLength(0);
  await search('one/001');
  expect(outputs().map(row => row.title)).toEqual([first]);
  await publication('');
  expect(outputs()).toHaveLength(2);
  await search('two/001');
  expect(sources()).toHaveLength(1);
  expect(outputs()).toHaveLength(0);
});

it('shows file conflicts and old receipts as history only, including after a filter recheck', async () => {
  const recorded = { ...receipt(a, first, 11), publishedOn: ['rednote' as const] };
  await render(recorded, { ...recorded, path: second, contentSha256: undefined });
  expect(outputs().map(o => o.dataset.contentStatus)).toEqual(['matched', 'unknown']);
  api.status.mockResolvedValue(['changed']);
  await publication('rednote');
  expect(outputs()).toHaveLength(0);
  await publication('unpublished');
  expect(outputs()).toHaveLength(0);
  await publication('');
  expect(outputs().map(o => o.dataset.contentStatus)).toEqual(['changed', 'unknown']);
  expect(document.querySelector('[data-testid=project-history]')).not.toBeNull();
  expect(document.querySelector('[data-testid=project-publication]')).toBeNull();
});
