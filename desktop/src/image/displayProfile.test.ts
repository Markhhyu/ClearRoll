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

const unsettled: DisplayProfile = { monitor: null, profile: { status: 'missing' } };
const left: DisplayProfile = { monitor: 'A', profile: { status: 'icc', sha256: 'first' } };
const right: DisplayProfile = { monitor: 'B', profile: { status: 'icc', sha256: 'second' } };

it('recovers the final screen without a further event or a transient missing draw', async () => {
  vi.useFakeTimers();
  const changed = vi.fn();
  const read = vi.fn().mockResolvedValueOnce(left).mockResolvedValueOnce(unsettled).mockResolvedValueOnce(right);
  const observer = watchDisplayProfile(read, changed);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(120);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(120);
  expect(changed.mock.calls).toEqual([[left]]);
  await vi.advanceTimersByTimeAsync(120);
  expect(changed.mock.calls).toEqual([[left], [right]]);
  observer.stop();
});

it('rechecks an unresolved display only once and then reports the fallback', async () => {
  vi.useFakeTimers();
  const changed = vi.fn();
  const read = vi.fn().mockResolvedValue(unsettled);
  const observer = watchDisplayProfile(read, changed);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(5000);
  expect(read).toHaveBeenCalledTimes(2);
  expect(changed.mock.calls).toEqual([[unsettled]]);
  observer.stop();
});

it.each<DisplayProfile>([
  { monitor: 'A', profile: { status: 'missing' } },
  { monitor: 'A', profile: { status: 'invalid' } },
  { monitor: null, profile: { status: 'compositor' } },
])('does not poll a stable fallback $profile.status', async (value) => {
  vi.useFakeTimers();
  const changed = vi.fn();
  const read = vi.fn().mockResolvedValue(value);
  const observer = watchDisplayProfile(read, changed);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(5000);
  expect(read).toHaveBeenCalledTimes(1);
  expect(changed.mock.calls).toEqual([[value]]);
  observer.stop();
});

it('cancels a scheduled retry on a newer event or teardown', async () => {
  vi.useFakeTimers();
  const changed = vi.fn();
  const read = vi.fn().mockResolvedValueOnce(unsettled).mockResolvedValueOnce(unsettled);
  const observer = watchDisplayProfile(read, changed);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(180);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(119);
  expect(read).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  observer.stop();
  await vi.advanceTimersByTimeAsync(1000);
  expect(read).toHaveBeenCalledTimes(2);
  expect(changed).not.toHaveBeenCalled();
});

it('ignores a late retry reply after a newer screen has settled', async () => {
  vi.useFakeTimers();
  const changed = vi.fn();
  let resolveLate!: (value: DisplayProfile) => void;
  const late = new Promise<DisplayProfile>((resolve) => { resolveLate = resolve; });
  const read = vi.fn().mockResolvedValueOnce(unsettled).mockReturnValueOnce(late).mockResolvedValueOnce(right);
  const observer = watchDisplayProfile(read, changed);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(240);
  observer.refresh();
  await vi.advanceTimersByTimeAsync(120);
  resolveLate(left);
  await vi.advanceTimersByTimeAsync(0);
  expect(changed.mock.calls).toEqual([[right]]);
  observer.stop();
});
