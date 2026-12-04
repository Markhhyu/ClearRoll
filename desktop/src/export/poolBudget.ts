// Synthetic reservations for native batch workers; no pixel buffers are
// allocated to estimate a job. Observations and reservations are distinct.
export const GIB = 1024 ** 3;
const MIB = 1024 ** 2;
export const RENDER_LANE_CAP = 4; // same as native HostPool.MAX_WORKERS
const HEADROOM = 1500;
const MAX_PIXELS = 14204 * 10652; // engine's full-frame wall

export interface RenderDimensions { width: number; height: number }
export interface RenderBudget { gpuBudgetGiB: number; hostBudgetGiB: number }
export interface RenderAdmission {
  lanes: number;
  /** Quality of the sampled baseline; future worker sizes are always estimates. */
  basis: 'measured' | 'estimated' | 'unavailable';
  gpuHeadroomBytes?: number;
  hostHeadroomBytes?: number;
  commitHeadroomBytes?: number;
  estimatedGpuBytesPerLane?: number;
  estimatedHostBytesPerLane?: number;
}

function bytes(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

export function admitRenderLanes(
  wanted: number, dimensions: readonly (RenderDimensions | null)[], report: Record<string, unknown> | null, budget: RenderBudget,
): RenderAdmission {
  const trackedGpu = bytes(report?.total_bytes);
  const deviceCapacity = bytes(report?.device_heap_capacity_bytes);
  const rss = bytes(report?.process_rss_bytes) || null;
  const availableRam = bytes(report?.system_physical_available_bytes);
  const availableCommit = bytes(report?.system_commit_available_bytes);
  const gpuLimit = bytes(budget.gpuBudgetGiB * GIB);
  const hostLimit = bytes(budget.hostBudgetGiB * GIB);
  const unavailable = { lanes: 1, basis: 'unavailable' } as const;
  if (!deviceCapacity || trackedGpu === null || availableRam === null || !gpuLimit || !hostLimit || !dimensions.length)
    return unavailable;

  let pixels = 0;
  for (const size of dimensions) {
    if (!size || !Number.isSafeInteger(size.width) || !Number.isSafeInteger(size.height) || size.width < 1 || size.height < 1
      || size.width * size.height > MAX_PIXELS) return unavailable;
    pixels = Math.max(pixels, size.width * size.height);
  }
  // The background pool uses one shared Vulkan process (`--pipeline`) so GPU
  // scratch is paid once regardless of logical lane depth, while host RAM scales
  // per in-flight decode/encode lane (capped at 4).
  const estimatedGpuBytesPerLane = 256 * MIB + pixels * 8 * 12;
  const estimatedHostBytesPerLane = 256 * MIB + pixels * 4 * 12;
  const gpuHeadroomBytes = Math.max(0, Math.min(gpuLimit, Math.floor(deviceCapacity * 0.75)) - trackedGpu);
  const hostHeadroomBytes = Math.max(0, Math.min(hostLimit - (rss ?? Math.max(GIB, trackedGpu)), availableRam - GIB));
  const commitHeadroomBytes = availableCommit === null ? undefined : Math.max(0, availableCommit - 3 * GIB);
  const gpuFits = gpuHeadroomBytes >= estimatedGpuBytesPerLane;
  const commitLanes = commitHeadroomBytes === undefined
    ? Infinity
    : commitHeadroomBytes >= estimatedGpuBytesPerLane
      ? Math.floor((commitHeadroomBytes - estimatedGpuBytesPerLane) / estimatedHostBytesPerLane)
      : 0;
  const lanes = !gpuFits ? 1 : Math.max(1, Math.min(
    Number.isFinite(wanted) ? Math.floor(wanted) : 1, dimensions.length, RENDER_LANE_CAP,
    rss === null ? 2 : RENDER_LANE_CAP,
    Math.floor(hostHeadroomBytes / estimatedHostBytesPerLane),
    commitLanes,
  ));
  return { lanes, basis: rss === null ? 'estimated' : 'measured', gpuHeadroomBytes, hostHeadroomBytes, commitHeadroomBytes,
    estimatedGpuBytesPerLane, estimatedHostBytesPerLane };
}

/** Sizing cannot hold the batch or the workspace lease indefinitely. The
 * native request has its own deadline; on abort, no new host is started. */
export function readRenderBudget(
  sample: () => Promise<Record<string, unknown>>, signal?: AbortSignal,
): Promise<Record<string, unknown> | null> {
  return new Promise((resolve) => {
    if (signal?.aborted) { resolve(null); return; }
    const finish = (report: Record<string, unknown> | null) => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abort);
      resolve(report);
    };
    const abort = () => finish(null);
    const timer = setTimeout(abort, HEADROOM);
    signal?.addEventListener('abort', abort, { once: true });
    void Promise.resolve().then(() => signal?.aborted ? null : sample()).then(finish, () => finish(null));
  });
}
