import { describe, expect, it } from 'vitest';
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

describe('batch runner', () => {
  it('runs every item on the pool lanes and releases workers before the lease', async () => {
    const p = pool();
    const seen: number[] = [];
    const { results, workers } = await runBatch({
      items: [1, 2, 3], wantedWorkers: 4, pool: p, beginLease, endLease,
      runOne: async (item, lane) => { seen.push(lane); return item * 2; },
    });
    expect(results).toEqual([2, 4, 6]);
    expect(workers).toBe(2);
    expect(seen.every((lane) => lane < 2)).toBe(true);
    expect(p.calls).toEqual(['ensure:4', 'shutdown']);
    expect(lease.end.at(-1)).toBe(7);
  });

  it('falls back to the interactive host when the pool cannot start', async () => {
    const p = pool({ ensure: async () => { throw new Error('no vram'); } });
    const errors: unknown[] = [];
    const { workers, results } = await runBatch({
      items: ['a', 'b'], wantedWorkers: 4, pool: p, beginLease, endLease,
      onPoolError: (e) => errors.push(e),
      runOne: async (item, lane) => `${item}:${lane}:${'x'}`,
    });
    expect(workers).toBe(1);
    expect(results).toEqual(['a:0:x', 'b:0:x']);
    expect(errors).toHaveLength(1);
    expect(p.calls).not.toContain('shutdown');
  });

  it('keeps a single item on the interactive host and always releases the lease', async () => {
    const p = pool();
    const before = lease.end.length;
    await runBatch({ items: [1], wantedWorkers: 4, pool: p, beginLease, endLease, runOne: async (i) => i });
    expect(p.calls).toEqual([]);
    expect(lease.end.length).toBe(before + 1);
  });
});