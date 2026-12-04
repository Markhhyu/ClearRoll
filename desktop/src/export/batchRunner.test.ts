import { describe, expect, it, vi } from 'vitest';
import { runBatch, type BatchPool } from './batchRunner';

function pool(over: Partial<BatchPool> = {}): BatchPool & { calls: string[] } {
  const calls: string[] = [];
  return {
    maxWorkers: 4, calls,
    available: () => true,
    ensure: async (n) => { calls.push(`ensure:${n}`); return { workers: 2 }; },
    shutdown: async () => { calls.push('shutdown'); },
    transport: (lane) => ({ lane }),
    ...over,
  };
}

const lease = { begin: 0, end: [] as (number | null)[] };
const beginLease = async () => { lease.begin++; return 7; };
const endLease = async (l: number | null) => { lease.end.push(l); };
const abundantBudget = { gpuBudgetGiB: 8, hostBudgetGiB: 12, dimensions: () => ({ width: 2000, height: 2000 }),
  sample: async () => ({ total_bytes: 0, device_heap_capacity_bytes: 16 * 1024 ** 3,
    process_rss_bytes: 1024 ** 3, system_physical_available_bytes: 16 * 1024 ** 3 }) };

describe('batch runner', () => {
  it('runs every item on the pool lanes and releases workers before the lease', async () => {
    const p = pool();
    const seen: number[] = [];
    const { results, workers } = await runBatch({
      items: [1, 2, 3], wantedWorkers: 4, pool: p, beginLease, endLease, budget: abundantBudget,
      runOne: async (item, lane) => { seen.push(lane); return item * 2; },
    });
    expect(results).toEqual([2, 4, 6]);
    expect(workers).toBe(2);
    expect(seen.every((lane) => lane < 2)).toBe(true);
    expect(p.calls).toEqual(['ensure:3', 'shutdown']);
    expect(lease.end.at(-1)).toBe(7);
  });

  it('falls back to the interactive host when the pool cannot start', async () => {
    const p = pool({ ensure: async () => { throw new Error('no vram'); } });
    const errors: unknown[] = [];
    const { workers, results } = await runBatch({
      items: ['a', 'b'], wantedWorkers: 4, pool: p, beginLease, endLease, budget: abundantBudget,
      onPoolError: (e) => errors.push(e),
      runOne: async (item, lane) => `${item}:${lane}:${'x'}`,
    });
    expect(workers).toBe(1);
    expect(results).toEqual(['a:0:x', 'b:0:x']);
    expect(errors).toHaveLength(1);
    expect(p.calls).toContain('shutdown');
  });

  it('keeps a single item on the interactive host and always releases the lease', async () => {
    const p = pool();
    const before = lease.end.length;
    await runBatch({ items: [1], wantedWorkers: 4, pool: p, beginLease, endLease, runOne: async (i) => i });
    expect(p.calls).toEqual([]);
    expect(lease.end.length).toBe(before + 1);
  });

  it('does not allow a call site without budget telemetry to bypass admission', async () => {
    const p = pool();
    const { workers } = await runBatch({
      items: [1, 2, 3], wantedWorkers: 4, pool: p, beginLease, endLease, runOne: async (i) => i,
    });
    expect(workers).toBe(1);
    expect(p.calls).toEqual([]);
  });

  it('uses the interactive host when budget telemetry does not answer', async () => {
    vi.useFakeTimers();
    try {
      const p = pool();
      const sample = vi.fn(() => new Promise<never>(() => {}));
      const pending = runBatch({
        items: [1, 2], wantedWorkers: 4, pool: p, beginLease, endLease,
        budget: { gpuBudgetGiB: 4, hostBudgetGiB: 6, dimensions: () => ({ width: 2000, height: 2000 }), sample },
        runOne: async (_item, lane, transport) => [lane, transport],
      });
      await vi.advanceTimersByTimeAsync(1500);
      expect(await pending).toEqual({ workers: 1, results: [[0, undefined], [0, undefined]] });
      expect(sample).toHaveBeenCalledOnce();
      expect(p.calls).toEqual([]);
    } finally {
      vi.useRealTimers();
    }
  });

  it('requests only admitted lanes and does not exceed them even if the pool reports more', async () => {
    const called: number[] = [];
    const p = pool({ ensure: async (request) => { called.push(request); return { workers: 9 }; } });
    const { results, workers } = await runBatch({
      items: [1, 2, 3, 4], wantedWorkers: 4, pool: p, beginLease, endLease,
      budget: { gpuBudgetGiB: 4, hostBudgetGiB: 2, dimensions: () => ({ width: 2500, height: 2500 }),
        sample: async () => ({ total_bytes: 128 * 1024 ** 2, device_heap_capacity_bytes: 12 * 1024 ** 3,
          process_rss_bytes: 768 * 1024 ** 2, system_physical_available_bytes: 12 * 1024 ** 3 }) },
      runOne: async (_item, lane) => lane,
    });
    expect(called).toEqual([2]);
    expect(workers).toBe(2);
    expect(results.every((lane) => lane < 2)).toBe(true);
    expect(p.calls).toEqual(['shutdown']);
  });

  it('cancels during a hung sizing call without starting the pool or running a frame', async () => {
    const p = pool();
    const stop = new AbortController();
    const runOne = vi.fn();
    const end = vi.fn(async () => {});
    let began!: () => void;
    const sampling = new Promise<void>((done) => { began = done; });
    const pending = runBatch({
      items: [1, 2], wantedWorkers: 4, pool: p, beginLease, endLease: end,
      signal: stop.signal, runOne,
      budget: { gpuBudgetGiB: 4, hostBudgetGiB: 6, dimensions: () => ({ width: 2000, height: 2000 }),
        sample: () => { began(); return new Promise<never>(() => {}); } },
    });
    await sampling;
    stop.abort();
    expect(await pending).toEqual({ workers: 1, results: [] });
    expect(end).toHaveBeenCalledWith(7);
    expect(runOne).not.toHaveBeenCalled();
    expect(p.calls).toEqual([]);
  });
});
