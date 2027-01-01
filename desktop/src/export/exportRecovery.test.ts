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
  const row: ReceiptRow = { source, outcome: { kind: 'written', width: 12, height: 8, path: next, carriesEdits: true, contentSha256: digest } };
  await job.received(0, row.outcome);
  await job.finish([row],
    async () => {
      expect(await loadReminders()).toEqual([expect.objectContaining({ path: next, digest })]);
      return true;
    });
  expect(await loadReminders()).toEqual([]);
});

it('keeps unknown registration distinct from unknown file delivery', async () => {
  const job = await dispatch();
  const first = job.at(0)!.id;
  await job.received(0, written.outcome);
  await job.finish([written], async () => false);
  await dismissReminder(first);
  const received = await loadReminders();
  expect(received).toEqual([expect.objectContaining({ source, path, digest })]);
  expect(received[0]!.id).not.toBe(first);
  await dismissReminder(received[0]!.id);
  expect(await loadReminders()).toEqual([]);
});

it('keeps an unresolved write and never erases a later attempt with an old dismissal', async () => {
  const job = await dispatch();
  await job.finish([{ source, outcome: { kind: 'interrupted' } }], async () => true);
  const first = job.at(0)!.id;
  await dismissReminder(first);
  const newer = await dispatch();
  await dismissReminder(first);
  expect(await loadReminders()).toEqual([newer.at(0)]);
});

it('still registers after a failed receipt update and keeps review on failed cleanup', async () => {
  const job = await dispatch();
  io.storeWrite.mockRejectedValue(new Error('unwritable'));
  const register = vi.fn(async () => true);
  await job.received(0, written.outcome);
  await job.finish([written], register);
  expect(register).toHaveBeenCalledOnce();
  expect(render).toHaveBeenLastCalledWith([job.at(0)]);
  expect(await loadReminders()).toEqual([job.at(0)]);
  await expect(dismissReminder(job.at(0)!.id)).rejects.toThrow();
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

const batch = ['A', 'B', 'C'].map(letter => ({
  source: 'D:/input/' + letter + '.dng', recipeSnapshot: recipe, path: 'D:/output/' + letter + '.png',
}));
const ack = (i: number): ReceiptRow => ({
  source: batch[i]!.source, outcome: {
    kind: 'written', width: 12, height: 8, path: batch[i]!.path, carriesEdits: true, contentSha256: String(i).repeat(64),
  },
});
async function group() {
  const job = new ExportRecovery(render);
  await job.begin(batch.map(r => r.source), new ExportTargets(), batch);
  return job;
}

it('separates acknowledged, attempted and undispatched work across restart', async () => {
  const job = await group();
  const [a, b, c] = [batch[0]!, batch[1]!, batch[2]!] as const;
  await job.prepare(a.source, recipe, { path: a.path, overwrite: false }, 0);
  await job.received(0, ack(0).outcome);
  await job.prepare(b.source, recipe, { path: b.path, overwrite: false }, 1);
  const [first, second, third] = await loadReminders();
  expect(first).toMatchObject({ source: a.source, digest: '0'.repeat(64) });
  expect(second).toMatchObject({ source: b.source, path: b.path });
  expect(second?.digest).toBeUndefined();
  expect(second?.waiting).toBeUndefined();
  expect(third).toMatchObject({ source: c.source, waiting: true });
  await dismissReminder(third!.id);
  const restart = new ExportRecovery(render);
  await expect(restart.begin([a.source, b.source, c.source], new ExportTargets())).rejects.toThrow();
  const targets = new ExportTargets();
  await restart.begin([c.source], targets);
  expect(targets.has(a.path)).toBe(true);
  expect(targets.has(b.path)).toBe(true);
  expect(targets.has(c.path)).toBe(false);
});

it('serializes out-of-order acknowledgements and protects a suffix retry against stale dismissal', async () => {
  const job = await group();
  const issue = (i: number) => job.prepare(batch[i]!.source, recipe, { path: batch[i]!.path, overwrite: false }, i);
  let resolve!: () => void;
  const gate = new Promise<void>(r => { resolve = r; });
  io.storeWrite.mockImplementationOnce(async (_a, _b, value) => { await gate; disk = structuredClone(value); });
  const first = issue(0);
  const second = issue(1);
  await Promise.resolve();
  expect(io.storeWrite).toHaveBeenCalledTimes(2);
  resolve();
  await Promise.all([first, second]);
  const stale = (await loadReminders())[0]!.id;
  await Promise.all([
    job.received(1, ack(1).outcome),
    job.prepare(batch[0]!.source, recipe, { path: path + '-2', overwrite: false }, 0),
    issue(2),
  ]);
  await dismissReminder(stale);
  const after = await loadReminders();
  expect(after.map(item => item.path)).toEqual([path + '-2', batch[1]!.path, batch[2]!.path]);
  expect(after[1]?.digest).toBe('1'.repeat(64));
  expect(after.some(item => item.waiting)).toBe(false);
});

it('does not drop a lane after an I/O error or assume which project registrations succeeded', async () => {
  const job = await group();
  for (const [i, item] of batch.entries()) await job.prepare(item.source, recipe, { ...target, path: item.path }, i);
  io.storeWrite.mockRejectedValueOnce(new Error('busy'));
  await Promise.all([job.received(2, ack(2).outcome), job.received(0, ack(0).outcome)]);
  const register = vi.fn(async () => false);
  await job.finish([ack(0), { source: batch[1]!.source, outcome: { kind: 'failed', message: 'refused' } }, ack(2)], register);
  expect(register).toHaveBeenCalledOnce();
  const kept = await loadReminders();
  expect(kept.map(r => r.source)).toEqual([batch[0]!.source, batch[2]!.source]);
  expect(kept.map(r => r.digest)).toEqual(['0'.repeat(64), undefined]);
});

it('keeps other originals protected when the undispatched photo is exported on its own', async () => {
  const job = await group();
  const a = batch[0]!;
  await job.prepare(a.source, recipe, target, 0);
  await dismissReminder(job.at(2)!.id);
  const retry = new ExportTargets();
  await new ExportRecovery(render).begin([batch[2]!.source], retry);
  expect(retry.has(a.source)).toBe(true);
  expect(retry.has(batch[1]!.source)).toBe(true);
});

it('retains failed inputs and pair exclusions after removing the first reminder', async () => {
  const job = new ExportRecovery(render);
  const paths = batch.map(r => r.source);
  const guard = ExportTargets.snapshotInputs([
    ...paths.map(path => ({ path, error: 'failed' })),
    { path: 'D:/pair', error: 'failed', pairInputs: ['D:/left', 'D:/right'] },
    { path: 'D:/unknown', error: 'failed', pairInputs: null },
  ]);
  await job.begin(paths, new ExportTargets(), batch, guard);
  await job.prepare(paths[0]!, recipe, target, 0);
  await job.received(0, ack(0).outcome);
  await dismissReminder(job.at(0)!.id);
  await dismissReminder(job.at(2)!.id);
  const retry = new ExportTargets();
  await new ExportRecovery(render).begin([paths[2]!], retry);
  for (const input of [...paths, 'D:/left', 'D:/right', 'D:/unknown']) expect(retry.has(input)).toBe(true);
  expect(retry.unreadablePair).toBe(true);
});

it('admits exactly 32 reminders and releases untouched slots on normal cancellation', async () => {
  const plan = Array.from({ length: 32 }, (_, i) => ({ source: source + i, recipeSnapshot: recipe, path: path + i }));
  const job = new ExportRecovery(render);
  await job.begin(plan.map(r => r.source), new ExportTargets(), plan);
  expect(await loadReminders()).toHaveLength(32);
  await job.finish(plan.map(({ source }) => ({ source, outcome: { kind: 'notStarted' } })), async () => true);
  expect(await loadReminders()).toEqual([]);
});

it('rejects a short batch that cannot fit before staging any of its members', async () => {
  disk = Array.from({ length: 30 }, (_, i) => ({ ...old, source: source + i, id: String(i) }));
  await expect(group()).rejects.toThrow();
  expect(io.workspaceEnd).toHaveBeenCalledExactlyOnceWith(7);
  expect(io.storeWrite).not.toHaveBeenCalled();
});
