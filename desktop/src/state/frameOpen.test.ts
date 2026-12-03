import { expect, it, vi } from 'vitest';
import { createFrameOpenLifecycle } from './frameOpen';

it('serializes opens and lets the next frame start after an earlier open rejects', async () => {
  const lifecycle = createFrameOpenLifecycle();
  const firstToken = lifecycle.begin();
  let fail!: (error: Error) => void;
  const first = lifecycle.enqueue(() => new Promise((_resolve, reject) => { fail = reject; }));
  const result = expect(first).rejects.toThrow('open failed');
  const secondToken = lifecycle.begin();
  const second = vi.fn(async () => {});
  const queued = lifecycle.enqueue(second);
  await vi.waitFor(() => expect(fail).toBeTypeOf('function'));
  expect(lifecycle.current).toBe(secondToken);
  expect(secondToken).not.toBe(firstToken);
  expect(second).not.toHaveBeenCalled();
  fail(new Error('open failed'));
  await result;
  await queued;
  expect(second).toHaveBeenCalledTimes(1);
});
