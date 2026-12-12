import { afterEach, expect, it, vi } from 'vitest';
import type { DisplayProfile } from '../platform';
import { displayDrawSnapshot, recordDisplayDraw, watchDisplayProfile } from './displayProfile';

afterEach(() => vi.useRealTimers());

it('redraws on monitor, profile or fallback changes and drops superseded replies', async () => {
  vi.useFakeTimers();
  const pending: Array<(value: DisplayProfile) => void> = [];
  const changed = vi.fn();
  const observer = watchDisplayProfile(() => new Promise((resolve) => pending.push(resolve)), changed);
  async function request() {
    observer.refresh();
    await vi.advanceTimersByTimeAsync(120);
    return pending.at(-1)!;
  }
  const first = await request();
  const second = await request();
  const current: DisplayProfile = { monitor: 'second', profile: { status: 'icc', sha256: 'p3' } };
  second(current);
  await Promise.resolve();
  first({ monitor: 'first', profile: { status: 'icc', sha256: 'srgb' } });
  await Promise.resolve();
  expect(changed).toHaveBeenCalledTimes(1);
  expect(changed).toHaveBeenLastCalledWith(current);

  (await request())(current);
  await Promise.resolve();
  expect(changed).toHaveBeenCalledTimes(1);

  (await request())({ ...current, profile: { status: 'invalid' } });
  await Promise.resolve();
  (await request())({ ...current, profile: { status: 'missing' } });
  await Promise.resolve();
  expect(changed).toHaveBeenCalledTimes(3);

  const closing = await request();
  observer.stop();
  closing(current);
  await Promise.resolve();
  expect(changed).toHaveBeenCalledTimes(3);
});

it('distinguishes a new monitor draw from a repaint and clears a failed lookup', async () => {
  vi.useFakeTimers();
  const profile: DisplayProfile = { monitor: 'A', profile: { status: 'icc', sha256: 'abc' } };
  const read = vi.fn().mockResolvedValueOnce(profile).mockRejectedValueOnce(new Error('unavailable'));
  const observer = watchDisplayProfile(read, recordDisplayDraw);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(130);
  const first = displayDrawSnapshot();
  expect(first.display).toEqual(profile);
  recordDisplayDraw(profile);
  expect(displayDrawSnapshot()).toEqual(first);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(130);
  expect(displayDrawSnapshot()).toEqual({ sequence: first.sequence + 1, display: null });
  observer.stop();
});
