// batchRunner.ts — the batch's lifecycle, out of the export page.
//
// A batch is: take the native workspace lease, bring up at most N pool workers
// (a pool that cannot start falls back to the interactive host), run every
// frame on a lane, then release the workers and the lease — in that order,
// whether the run finished, failed or was stopped.
//
// The page keeps what is React: the progress bar, the log and the active job.

import { runPooled } from './poolBatch';
import { admitRenderLanes, readRenderBudget, RENDER_LANE_CAP, type RenderAdmission, type RenderBudget, type RenderDimensions } from './poolBudget';

export interface BatchPool<Worker = unknown> {
  readonly maxWorkers: number;
  available(): boolean;
  ensure(count: number): Promise<{ workers: number }>;
  shutdown(): Promise<void>;
  /** The lane's transport; only called when more than one worker runs. */
  transport(lane: number): Worker;
}

export interface BatchRunOptions<T, R, Worker = unknown> {
  readonly items: readonly T[];
  /** The user's preference; clamped to the pool and to one. */
  readonly wantedWorkers: number;
  readonly pool: BatchPool<Worker>;
  readonly signal?: AbortSignal;
  readonly budget?: RenderBudget & {
    dimensions(item: T): RenderDimensions | 'skip' | null;
    sample(): Promise<Record<string, unknown>>;
  };
  beginLease(): Promise<number | null>;
  endLease(lease: number | null): Promise<void>;
  runOne(item: T, lane: number, transport: Worker | undefined): Promise<R>;
  onWorkers?(workers: number): void;
  onAdmission?(decision: RenderAdmission): void;
  onPoolError?(error: unknown): void;
  onShutdownError?(error: unknown): void;
  onLeaseError?(error: unknown): void;
}

/**
 * Run every item on a lane. Workers are shut down before the lease is
 * released; a shutdown or release failure is reported, never thrown, so the
 * batch's own results survive it.
 */
export async function runBatch<T, R, Worker = unknown>(options: BatchRunOptions<T, R, Worker>): Promise<{ results: R[]; workers: number }> {
  const { pool } = options;
  let lease: number | null = null;
  let workers = 1;
  let attemptedPool = false;
  const shutdown = async () => {
    if (!attemptedPool) return;
    attemptedPool = false;
    await pool.shutdown().catch((error) => (options.onShutdownError ?? options.onPoolError)?.(error));
  };
  const stopped = () => options.signal?.aborted === true;
  try {
    if (stopped()) return { results: [], workers };
    lease = await options.beginLease();
    const requested = Math.floor(options.wantedWorkers);
    const wanted = Number.isFinite(requested)
      ? Math.max(1, Math.min(RENDER_LANE_CAP, pool.maxWorkers, requested, options.items.length)) : 1;
    let admitted = 1;
    if (wanted > 1 && pool.available() && options.budget && !stopped()) {
      const budget = options.budget;
      const dimensions = options.items.map(budget.dimensions).filter((size) => size !== 'skip');
      const report = await readRenderBudget(budget.sample, options.signal);
      if (stopped()) return { results: [], workers };
      const decision = admitRenderLanes(wanted, dimensions, report, budget);
      admitted = decision.lanes;
      options.onAdmission?.(decision);
    }
    if (admitted > 1 && pool.available() && !stopped()) {
      try {
        // Native startup may spawn some hosts before rejecting. Stop those
        // before falling back to the interactive host and in every exit path.
        attemptedPool = true;
        const summary = await pool.ensure(admitted);
        workers = Number.isSafeInteger(summary.workers) ? Math.max(1, Math.min(admitted, summary.workers)) : 1;
        if (workers > 1 && !stopped()) options.onWorkers?.(workers);
      } catch (error) {
        workers = 1;
        options.onPoolError?.(error);
      }
      if (workers === 1) await shutdown();
    }
    if (stopped()) return { results: [], workers };
    const results = await runPooled(options.items, workers, (item, _index, lane) =>
      options.runOne(item, lane, workers > 1 ? pool.transport(lane) : undefined), options.signal);
    return { results, workers };
  } finally {
    await shutdown();
    if (lease !== null) await options.endLease(lease).catch((error) => (options.onLeaseError ?? options.onPoolError)?.(error));
  }
}
