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
});