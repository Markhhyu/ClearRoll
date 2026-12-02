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
});
