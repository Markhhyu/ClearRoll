import { afterEach, describe, expect, it, vi } from 'vitest';
import { RenderScheduler } from './renderScheduler';

afterEach(() => vi.useRealTimers());

describe('render scheduler', () => {
  it('invalidates the wire and reports the current generation', () => {
    const s = new RenderScheduler();
    const first = s.invalidate();
    expect(s.current).toBe(first);
    expect(s.isCurrent(first)).toBe(true);
    const second = s.invalidate();
    expect(s.isCurrent(first)).toBe(false);
    expect(s.isCurrent(second)).toBe(true);
  });

  it('replaces a queued full render and runs it with its generation', () => {
    vi.useFakeTimers();
    const s = new RenderScheduler();
    const runs: number[] = [];
    s.scheduleFull((gen) => runs.push(gen));
    s.scheduleFull((gen) => runs.push(gen));
    vi.advanceTimersByTime(399);
    expect(runs).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(runs).toHaveLength(1);
  });

  it('drops both queued prints on a newer edit', () => {
    vi.useFakeTimers();
    const s = new RenderScheduler();
    const runs: string[] = [];
    s.scheduleFull(() => runs.push('full'));
    s.schedulePair(() => runs.push('pair'));
    s.cancelQueued();
    vi.advanceTimersByTime(1000);
    expect(runs).toEqual([]);
    expect(s.pairPending()).toBe(false);
  });

  it('holds the full frame while a local edit is recent', () => {
    vi.useFakeTimers();
    const s = new RenderScheduler();
    const runs: string[] = [];
    s.scheduleLocalFull(() => runs.push('full'));
    expect(s.localEditActive).toBe(true);
    vi.advanceTimersByTime(4999);
    expect(runs).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(runs).toEqual(['full']);
    expect(s.localEditActive).toBe(false);
  });

  it('clearLocalFull releases the local edit hold immediately without firing the stale timer', () => {
    vi.useFakeTimers();
    const s = new RenderScheduler();
    const runs: string[] = [];
    s.scheduleLocalFull(() => runs.push('full'));
    expect(s.localEditActive).toBe(true);
    s.clearLocalFull();
    expect(s.localEditActive).toBe(false);
    vi.advanceTimersByTime(6000);
    expect(runs).toEqual([]);
  });

  it('keeps independent generations for the source preview and the neutral pick', () => {
    const s = new RenderScheduler();
    const original = s.bumpOriginal();
    const neutral = s.bumpNeutral();
    expect(s.isCurrentOriginal(original)).toBe(true);
    expect(s.isCurrentNeutral(neutral)).toBe(true);
    s.bumpOriginal();
    expect(s.isCurrentOriginal(original)).toBe(false);
    expect(s.isCurrentNeutral(neutral)).toBe(true);
  });

  it('debounces a re-decode and marks it started', () => {
    vi.useFakeTimers();
    const s = new RenderScheduler();
    const runs: string[] = [];
    s.scheduleDecode(() => runs.push('old'));
    s.scheduleDecode(() => runs.push('new'));
    vi.advanceTimersByTime(349);
    expect(runs).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(runs).toEqual(['new']);
    expect(s.decodePending()).toBe(false);
    s.scheduleDecode(() => { runs.push('running'); s.decodeStarted(); });
    expect(s.decodePending()).toBe(true);
    vi.advanceTimersByTime(350);
    expect(runs).toEqual(['new', 'running']);
    expect(s.decodePending()).toBe(false);
  });

  it('admits import previews only after the quiet window, with no render on the wire', async () => {
    vi.useFakeTimers();
    const s = new RenderScheduler();
    const run = vi.fn(async () => {});
    const queue = s.createImportPreviewQueue(run);
    queue.replace([{ path: 'a.ARW', key: 'a-v1' }]);
    s.inFlight = true;
    s.resumePreviewsWhenIdle(() => true);
    await vi.advanceTimersByTimeAsync(1200);
    expect(run).not.toHaveBeenCalled();

    s.inFlight = false;
    s.resumePreviewsWhenIdle(() => true);
    await vi.advanceTimersByTimeAsync(1199);
    expect(run).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(run).toHaveBeenCalledOnce();
  });

  it('aborts foreground-obsolete import output without opening a second worker slot', async () => {
    vi.useFakeTimers();
    const s = new RenderScheduler();
    let release!: () => void;
    const run = vi.fn((_job: { path: string }, _signal: AbortSignal) => new Promise<void>((done) => { release = done; }));
    const queue = s.createImportPreviewQueue(run);
    queue.replace([{ path: 'a.ARW', key: 'a-v1' }, { path: 'b.ARW', key: 'b-v1' }]);
    s.resumePreviewsWhenIdle(() => true);
    await vi.advanceTimersByTimeAsync(1200);
    expect(run).toHaveBeenCalledOnce();

    s.foregroundWork();
    expect(run.mock.calls[0]![1].aborted).toBe(true);
    queue.setCurrent('b.ARW');
    s.resumePreviewsWhenIdle(() => true);
    await vi.advanceTimersByTimeAsync(1200);
    expect(run).toHaveBeenCalledOnce();
    release();
    await vi.advanceTimersByTimeAsync(0);
    expect(run.mock.calls.map(([job]) => job.path)).toEqual(['a.ARW', 'b.ARW']);
    expect(queue.getSnapshot()).toMatchObject({ completed: 0, pending: 1 });
    release();
    await queue.whenIdle();
  });
});
