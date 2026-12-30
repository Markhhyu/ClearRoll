import { beforeEach, expect, it, vi } from 'vitest';
import { encodeFrame } from '@shared/framing';
import { beginTrial } from './tauriTrial';

const fake = vi.hoisted(() => ({ invoke: vi.fn(), listen: vi.fn(), unlisten: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: fake.invoke }));
vi.mock('@tauri-apps/api/event', () => ({ listen: fake.listen }));

let next = 0;
const response = (result: unknown) => encodeFrame({ ok: true, result }).buffer;
const call = async (cmd: string, args: { method: string }) => {
  if (cmd === 'trial_begin') return ++next;
  if (cmd === 'trial_end') return;
  if (cmd !== 'trial_request') throw Error('Unexpected command');
  if (args.method === 'hello') return response({ protocol: 1 });
  if (args.method === 'open') return response({ session: 's1' });
  return response({});
};
beforeEach(() => {
  vi.resetAllMocks();
  next = 0;
  fake.invoke.mockImplementation(call);
  fake.listen.mockResolvedValue(fake.unlisten);
});

it('routes every operation to the same background id and releases it once', async () => {
  const control = new AbortController(), failed = vi.fn();
  const worker = await beginTrial(control.signal, failed);
  const event = fake.listen.mock.calls[0]![1];
  event({ payload: 15 });
  expect(failed).not.toHaveBeenCalled();
  const host = worker.host;
  await host.open('A.png', {}, null, 1, 'trial', { profileRoots: [] });
  await host.retouchSync!('s1', [], 'trial');
  await host.cancel('s1', 'trial');
  await host.close('s1');
  event({ payload: 1 });
  expect(failed).toHaveBeenCalledTimes(1);
  control.abort();
  await worker.release();
  const calls = fake.invoke.mock.calls;
  expect(calls.map(([cmd, args]) => cmd === 'trial_request' ? args.method : cmd))
    .toEqual(['trial_begin', 'hello', 'open', 'retouch_sync', 'cancel', 'close', 'trial_end']);
  expect(calls.slice(1).every(([, args]) => args.id === 1)).toBe(true);
  expect(fake.unlisten).toHaveBeenCalledOnce();
  await expect(host.close('s1')).rejects.toThrow();
  expect(calls).toHaveLength(7);
});

it('drains a late launch without sending a single image request', async () => {
  let done!: (id: number) => void;
  fake.invoke.mockImplementationOnce(() => new Promise(resolve => { done = resolve; }));
  const control = new AbortController();
  const opening = beginTrial(control.signal, vi.fn());
  control.abort();
  done(41);
  await expect(opening).rejects.toThrow();
  expect(fake.invoke.mock.calls).toEqual([['trial_begin'], ['trial_end', { id: 41 }]]);
  expect(fake.listen).not.toHaveBeenCalled();
});

it('discards a late open and ignores its failure event after the next sheet takes over', async () => {
  const first = new AbortController(), failed = vi.fn();
  const old = await beginTrial(first.signal, failed);
  let finish!: (result: ArrayBufferLike) => void;
  fake.invoke.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const task = old.host.open('A.png', {}, null, 1, 'job', { profileRoots: [] });
  first.abort();
  await old.release();
  const live = await beginTrial(new AbortController().signal, failed);
  finish(response({ session: 's1' }));
  await expect(task).rejects.toThrow();
  expect(await live.host.open('B.png', {}, null, 1, 'job', { profileRoots: [] })).toEqual({ session: 's1' });
  for (const [, event] of fake.listen.mock.calls) event({ payload: 1 });
  expect(failed).not.toHaveBeenCalled();
  await live.release();
  expect(fake.invoke.mock.calls.filter(([cmd]) => cmd === 'trial_end').map(([, args]) => args.id)).toEqual([1, 2]);
});

it('returns a reservation if subscribing to process status fails', async () => {
  fake.listen.mockRejectedValueOnce(Error('closed window'));
  await expect(beginTrial(new AbortController().signal, vi.fn())).rejects.toThrow('closed window');
  expect(fake.invoke.mock.calls).toEqual([['trial_begin'], ['trial_end', { id: 1 }]]);
});

it('identifies only an occupied slot on begin and preserves other errors', async () => {
  const begin = () => beginTrial(new AbortController().signal, vi.fn());
  fake.invoke.mockRejectedValueOnce('background host busy');
  await expect(begin()).rejects.toMatchObject({ method: 'trial_begin', code: 'busy' });
  fake.invoke.mockRejectedValueOnce('background host busy (unknown)');
  await expect(begin()).rejects.toBe('background host busy (unknown)');
  expect(fake.invoke.mock.calls.map(([name]) => name)).toEqual(['trial_begin', 'trial_begin']);
  expect(fake.listen).not.toHaveBeenCalled();
});
