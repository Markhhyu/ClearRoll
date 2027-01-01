import { beforeEach, expect, it, vi } from 'vitest';
import { ExportRecovery, dismissReminder, loadReminders, type Reminder } from './exportRecovery';
import { ExportTargets } from './exportDelivery';
import type { ReceiptRow } from './BatchReceipt';

const io = vi.hoisted(() => ({
  kind: 'tauri', storeRead: vi.fn(), storeWrite: vi.fn(), workspaceBegin: vi.fn(), workspaceEnd: vi.fn(),
}));
vi.mock('../platform', () => ({ platform: () => io }));

const source = 'D:/input/test.dng';
const path = 'D:/output/test.png';
const target = { path, overwrite: false };
const recipe = 'EV +0.25';
const digest = 'a'.repeat(64);
const written: ReceiptRow = { source, outcome: { kind: 'written', width: 12, height: 8, path, carriesEdits: true, contentSha256: digest } };
const old: Reminder = { ...target, source, id: 'previous', recipeSnapshot: recipe };
let disk: unknown;
const render = vi.fn();
beforeEach(() => {
  vi.resetAllMocks();
  disk = null;
  io.storeRead.mockImplementation(async () => structuredClone(disk));
  io.storeWrite.mockImplementation(async (_area, _file, rows) => { disk = structuredClone(rows); });
  io.workspaceBegin.mockResolvedValue(7);
  io.workspaceEnd.mockResolvedValue(undefined);
});

async function dispatch() {
  const job = new ExportRecovery(render);
  await job.begin([source], new ExportTargets());
  await job.prepare(source, recipe, target);
  expect(await loadReminders()).toEqual([expect.objectContaining({ source, path, recipeSnapshot: recipe })]);
  return job;
}

it('checks the locked list again for stale windows and protects the requested path across batches', async () => {
  expect(await loadReminders()).toEqual([]);
  disk = [old];
  const job = new ExportRecovery(render);
  await expect(job.begin(['other', 'd:\\INPUT\\Test.dng'], new ExportTargets())).rejects.toThrow();
  expect(io.workspaceEnd).toHaveBeenCalledExactlyOnceWith(7);
  const targets = new ExportTargets();
  await job.begin(['other'], targets);
  expect(targets.has('d:/output/TEST.png')).toBe(true);
  expect(io.storeWrite).not.toHaveBeenCalled();
});

it('persists only the final suffix and receipt until registration finishes', async () => {
  const job = await dispatch();
  const next = path + '-2.png';
  await job.prepare(source, recipe, { ...target, path: next });
  expect(await loadReminders()).toEqual([expect.objectContaining({ path: next })]);
  await job.finish({ source, outcome: { kind: 'written', width: 12, height: 8, path: next, carriesEdits: true, contentSha256: digest } },
    async () => {
      expect(await loadReminders()).toEqual([expect.objectContaining({ path: next, digest })]);
      return true;
    });
  expect(await loadReminders()).toEqual([]);
});

it('keeps unknown registration distinct from unknown file delivery', async () => {
  const job = await dispatch();
  await job.finish(written, async () => false);
  await dismissReminder(job.current!.id);
  const received = await loadReminders();
  expect(received).toEqual([expect.objectContaining({ source, path, digest })]);
  expect(received[0]!.id).not.toBe(job.current!.id);
  await dismissReminder(received[0]!.id);
  expect(await loadReminders()).toEqual([]);
});

it('keeps an unresolved write and never erases a later attempt with an old dismissal', async () => {
  const job = await dispatch();
  await job.finish({ source, outcome: { kind: 'interrupted' } }, async () => true);
  const first = job.current!.id;
  await dismissReminder(first);
  const newer = await dispatch();
  await dismissReminder(first);
  expect(await loadReminders()).toEqual([newer.current]);
});

it('still registers after a failed receipt update and keeps review on failed cleanup', async () => {
  const job = await dispatch();
  io.storeWrite.mockRejectedValue(new Error('unwritable'));
  const register = vi.fn(async () => true);
  await job.finish(written, register);
  expect(register).toHaveBeenCalledOnce();
  expect(render).toHaveBeenLastCalledWith([job.current]);
  expect(await loadReminders()).toEqual([job.current]);
  await expect(dismissReminder(job.current!.id)).rejects.toThrow();
  expect(io.workspaceEnd).toHaveBeenCalledWith(7);
});

it('does not evict unresolved rows or accept damage as an empty list', async () => {
  for (disk of [{}, [old, old], [{ ...old, digest: 'invalid' }], [{ ...old, source: '' }]]) {
    await expect(loadReminders()).rejects.toThrow();
  }
  disk = Array.from({ length: 32 }, (_, i) => ({ ...old, source: source + i, id: String(i) }));
  const job = new ExportRecovery(render);
  await job.begin([source], new ExportTargets());
  await expect(job.prepare(source, recipe, target)).rejects.toThrow();
  expect(io.storeWrite).not.toHaveBeenCalled();
});
