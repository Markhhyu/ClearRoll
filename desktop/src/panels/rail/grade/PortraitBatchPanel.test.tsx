// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { t } from '../../../i18n';
import { PortraitBatchPanel } from './PortraitBatchPanel';

const f = vi.hoisted(() => ({
  state: { picked: ['A.jpg', 'B.jpg'] },
  scan: vi.fn(), apply: vi.fn(),
}));
vi.mock('../../../state/session', () => ({
  useSession: (select: (s: typeof f.state) => unknown) => select(f.state),
  sessionStore: { getState: () => f.state },
}));
vi.mock('../../../state/photoFlow', () => ({ allowEditorBatch: () => true, useFlow: () => undefined }));
vi.mock('../../../state/library', () => ({ useLibrary: () => [] }));
vi.mock('../../../state/portraitBatch', () => ({ scanPortraits: f.scan, applyPortraits: f.apply }));

let root: Root;
let node: HTMLDivElement;
const panel = () => <PortraitBatchPanel options={{}} disabled={false} />;
const boxes = () => Array.from(node.querySelectorAll('input'));
const toggle = (index: number) => act(async () => boxes()[index]!.click());
const button = (name: string) => node.querySelector<HTMLButtonElement>(`[data-testid="portrait-batch-${name}"]`);
const scan = () => act(async () => button('scan')!.click());

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  f.scan.mockReset().mockResolvedValue({
    rows: f.state.picked.map(path => ({ path, report: { amount: 55 }, before: 'before', after: 'after' })),
    skipped: [],
  });
  f.apply.mockReset().mockResolvedValue({ changed: 1, skipped: [], warnings: [], undo: vi.fn() });
  node = document.createElement('div');
  root = createRoot(node);
  await act(async () => root.render(panel()));
  await scan();
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.unstubAllGlobals();
});

it('keeps an exclusion and submits only the checked photo after leaving and returning to the panel', async () => {
  await toggle(1);
  expect(boxes().map(box => box.checked)).toEqual([true, false]);
  await act(async () => root.render(null));
  await act(async () => root.render(panel()));
  expect(f.scan).toHaveBeenCalledTimes(1);
  expect(boxes().map(box => box.checked)).toEqual([true, false]);
  await act(async () => button('apply')!.click());
  expect(f.apply).toHaveBeenCalledExactlyOnceWith([expect.objectContaining({ path: 'A.jpg' })]);
});

it('retains an empty selection until the user starts another scan', async () => {
  await toggle(0);
  await toggle(1);
  await act(async () => root.render(null));
  await act(async () => root.render(panel()));
  expect(button('apply')).toBeNull();
  expect(f.apply).not.toHaveBeenCalled();
  await scan();
  expect(boxes().map(box => box.checked)).toEqual([true, true]);
  expect(f.scan).toHaveBeenCalledTimes(2);
});

it('keeps the prior confirmed undo after a scan and a fully skipped apply, then consumes it once', async () => {
  const undo = vi.fn().mockResolvedValue({ restored: 1, skipped: [], warnings: [] });
  const empty = vi.fn();
  f.apply.mockResolvedValueOnce({ changed: 1, skipped: [], warnings: [], undo })
    .mockResolvedValueOnce({ changed: 0, skipped: f.state.picked.map(path => ({ path, reason: 'conflict' })),
      warnings: [], undo: empty });
  const restore = () => Array.from(node.querySelectorAll('button')).find(b => b.textContent?.startsWith(t('portrait.undo')));
  await toggle(1);
  await act(async () => button('apply')!.click());
  expect(restore()).toBeDefined();
  await scan();
  await act(async () => button('apply')!.click());
  expect(restore()).toBeDefined();
  expect(restore()?.textContent).toContain('1');
  expect(restore()?.title).toBe('A.jpg');
  await act(async () => restore()!.click());
  expect(undo).toHaveBeenCalledTimes(1);
  expect(empty).not.toHaveBeenCalled();
  expect(restore()).toBeUndefined();
});

it('names only the successfully saved photos when a new partial batch replaces the last undo', async () => {
  const previous = vi.fn();
  const undo = vi.fn().mockResolvedValue({ restored: 1, skipped: [], warnings: [] });
  f.apply.mockResolvedValueOnce({ changed: 1, skipped: [], warnings: [], undo: previous })
    .mockResolvedValueOnce({ changed: 1, skipped: [{ path: 'A.jpg', reason: 'conflict' }], warnings: [], undo });
  await toggle(1);
  await act(async () => button('apply')!.click());
  expect(node.querySelector<HTMLButtonElement>('button[title]')?.title).toBe('A.jpg');
  await scan();
  await act(async () => button('apply')!.click());
  const restore = node.querySelector<HTMLButtonElement>('button[title]');
  expect(restore?.title).toBe('B.jpg');
  expect(restore?.textContent).toContain('1');
  expect(node.querySelector('[role="status"]')?.textContent).toContain(t('portrait.unconfirmed'));
  expect(node.querySelector('[data-testid="portrait-batch-undo-paths"]')?.textContent).toBe('B.jpg');
  await act(async () => restore!.click());
  expect(undo).toHaveBeenCalledTimes(1);
  expect(previous).not.toHaveBeenCalled();
});

it('warns on missing write and restore receipts without expanding the last confirmed undo', async () => {
  // A lost readback can look exactly like a refusal before the write.
  const lost = (path: string) => ({ path, reason: 'EXTERNAL_EDIT_CONFLICT' });
  const undo = vi.fn().mockResolvedValue({ restored: 0, skipped: [lost('A.jpg')], warnings: [] });
  const uncertain = vi.fn();
  f.apply.mockResolvedValueOnce({ changed: 1, skipped: [], warnings: [], undo })
    .mockResolvedValueOnce({ changed: 0, skipped: [lost('B.jpg')], warnings: [], undo: uncertain });
  await toggle(1);
  await act(async () => button('apply')!.click());
  await scan();
  await toggle(0);
  await act(async () => button('apply')!.click());
  const status = () => node.querySelector('[role="status"]')?.textContent;
  expect(status()).toContain(t('portrait.saved') + ' 0');
  expect(status()).toContain(t('portrait.unconfirmed'));
  expect(status()).toContain('B.jpg');
  expect(node.querySelector('[data-testid="portrait-batch-undo-paths"]')?.textContent).toBe('A.jpg');
  expect(undo).not.toHaveBeenCalled();
  await act(async () => node.querySelector<HTMLButtonElement>('button[title]')!.click());
  expect(status()).toContain(t('portrait.restore') + ' 0');
  expect(status()).toContain(t('portrait.unconfirmed'));
  expect(status()).toContain('A.jpg');
  expect(undo).toHaveBeenCalledTimes(1);
  expect(uncertain).not.toHaveBeenCalled();
  expect(f.apply).toHaveBeenCalledTimes(2);
});
