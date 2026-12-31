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

const rejection = (code: string) => encodeFrame({ ok: false, error: { code, message: 'failed' } }).buffer;

it.each(['not_running', 'host_exited'])('invalidates the sheet on %s without waiting for an exit event', async code => {
  const control = new AbortController(), failed = vi.fn();
  const worker = await beginTrial(control.signal, failed);
  let finish!: (result: ArrayBufferLike) => void;
  fake.invoke.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const pending = worker.host.open('A.png', {}, null, 1, 'job', { profileRoots: [] });
  fake.invoke.mockResolvedValueOnce(rejection(code));
  await expect(worker.host.cancel('s1', 'job')).rejects.toMatchObject({ code });
  expect(failed).toHaveBeenCalledOnce();
  fake.listen.mock.calls[0]![1]({ payload: 1 });
  finish(response({ session: 's1' }));
  await expect(pending).rejects.toThrow('Expired trial');
  await expect(worker.host.close('s1')).rejects.toThrow('Expired trial');
  expect(failed).toHaveBeenCalledOnce();
  control.abort();
  await worker.release();
  expect(fake.invoke.mock.calls.map(([cmd, args]) => args?.method ?? cmd))
    .toEqual(['trial_begin', 'hello', 'open', 'cancel', 'trial_end']);
});

it('ignores a fatal reply after release even when the next sheet has the same session name', async () => {
  const failed = vi.fn(), old = await beginTrial(new AbortController().signal, failed);
  expect(await old.host.open('A.png', {}, null, 1, 'job', { profileRoots: [] })).toEqual({ session: 's1' });
  let finish!: (result: ArrayBufferLike) => void;
  fake.invoke.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const pending = old.host.close('s1');
  await old.release();
  const current = await beginTrial(new AbortController().signal, failed);
  expect(await current.host.open('B.png', {}, null, 1, 'job', { profileRoots: [] })).toEqual({ session: 's1' });
  finish(rejection('host_exited'));
  await expect(pending).rejects.toMatchObject({ code: 'host_exited' });
  await current.host.close('s1');
  expect(failed).not.toHaveBeenCalled();
  await current.release();
});

it('does not treat image errors, missing frames, timeouts or cancellation as host exits', async () => {
  const failed = vi.fn(), worker = await beginTrial(new AbortController().signal, failed);
  for (const code of ['decode_failed', 'ipc_frame_missing', 'timeout', 'cancelled', 'busy']) {
    fake.invoke.mockResolvedValueOnce(rejection(code));
    await expect(worker.host.open('A.png', {}, null, 1, 'job', { profileRoots: [] })).rejects.toMatchObject({ code });
  }
  expect(await worker.host.open('B.png', {}, null, 1, 'job', { profileRoots: [] })).toEqual({ session: 's1' });
  expect(failed).not.toHaveBeenCalled();
  await worker.release();
});

it('stops requests immediately on the event and ignores the same exit in a pending reply', async () => {
  const failed = vi.fn(), worker = await beginTrial(new AbortController().signal, failed);
  let finish!: (result: ArrayBufferLike) => void;
  fake.invoke.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const task = worker.host.open('A.png', {}, null, 1, 'job', { profileRoots: [] });
  fake.listen.mock.calls[0]![1]({ payload: 1 });
  await expect(worker.host.close('s1')).rejects.toThrow('Expired trial');
  finish(rejection('host_exited'));
  await expect(task).rejects.toMatchObject({ code: 'host_exited' });
  expect(failed).toHaveBeenCalledOnce();
  await worker.release();
});

it('releases the reservation once on a lost worker during hello', async () => {
  fake.invoke.mockResolvedValueOnce(1).mockResolvedValueOnce(rejection('not_running'));
  const failed = vi.fn();
  await expect(beginTrial(new AbortController().signal, failed)).rejects.toMatchObject({ code: 'not_running' });
  fake.listen.mock.calls[0]![1]({ payload: 1 });
  expect(failed).toHaveBeenCalledOnce();
  expect(fake.invoke.mock.calls.map(([cmd, args]) => args?.method ?? cmd)).toEqual(['trial_begin', 'hello', 'trial_end']);
});
