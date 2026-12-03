// batchRunner.ts — the batch's lifecycle, out of the export page.
//
// A batch is: take the native workspace lease, bring up at most N pool workers
// (a pool that cannot start falls back to the interactive host), run every
// frame on a lane, then release the workers and the lease — in that order,
// whether the run finished, failed or was stopped.
//
// The page keeps what is React: the progress bar, the log and the active job.

import { runPooled } from './poolBatch';

export interface BatchPool {
  readonly maxWorkers: number;
  available(): boolean;
  ensure(count: number): Promise<{ workers: number }>;
  shutdown(): Promise<void>;
  /** The lane's transport; only called when more than one worker runs. */
  transport(lane: number): unknown;
}

export interface BatchRunOptions<T, R> {
  readonly items: readonly T[];
  /** The user's preference; clamped to the pool and to one. */
  readonly wantedWorkers: number;
  readonly pool: BatchPool;
  beginLease(): Promise<number | null>;
  endLease(lease: number | null): Promise<void>;
  runOne(item: T, lane: number, transport: unknown): Promise<R>;
  onWorkers?(workers: number): void;
  onPoolError?(error: unknown): void;
  onShutdownError?(error: unknown): void;
  onLeaseError?(error: unknown): void;
}

/**
 * Run every item on a lane. Workers are shut down before the lease is
 * released; a shutdown or release failure is reported, never thrown, so the
 * batch's own results survive it.
 */
export async function runBatch<T, R>(options: BatchRunOptions<T, R>): Promise<{ results: R[]; workers: number }> {
  const { pool } = options;
  let lease: number | null = null;
  let workers = 1;
  try {
    lease = await options.beginLease();
    const wanted = Math.min(pool.maxWorkers, Math.max(1, Math.floor(options.wantedWorkers || 1)));
    if (wanted > 1 && options.items.length > 1 && pool.available()) {
      try {
        const summary = await pool.ensure(wanted);
        workers = Math.max(1, summary.workers);
        if (workers > 1) options.onWorkers?.(workers);
      } catch (error) {
        workers = 1;
        options.onPoolError?.(error);
      }
    }
    const results = await runPooled(options.items, workers, (item, _index, lane) =>
      options.runOne(item, lane, workers > 1 ? pool.transport(lane % workers) : undefined));
    return { results, workers };
  } finally {
    if (workers > 1) await pool.shutdown().catch((error) => (options.onShutdownError ?? options.onPoolError)?.(error));
    if (lease !== null) await options.endLease(lease).catch((error) => (options.onLeaseError ?? options.onPoolError)?.(error));
  }
}