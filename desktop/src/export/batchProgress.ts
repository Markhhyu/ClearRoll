// One batch owns its request ids. Late events from a previous frame or a
// retried destination cannot move the next frame's progress.
interface InFlight {
  name: string;
  id: string;
  stage: string | null;
  fraction: number;
  credit: number;
  started: number;
}

export interface ExportProgress {
  done: number;
  total: number;
  running: number;
  current?: Readonly<InFlight>;
  stopped?: boolean;
}

export function progressPercent(p: ExportProgress): number {
  if (p.done === p.total) return 100;
  return Math.min(99, Math.round(100 * (p.done + p.running) / Math.max(1, p.total)));
}

export function trackBatch(total: number, publish: (p: ExportProgress) => void) {
  const lanes = new Map<number, InFlight>();
  let done = 0;
  function update(stopped = false) {
    let running = 0;
    let current: InFlight | undefined;
    for (const frame of lanes.values()) {
      running += frame.credit;
      if (frame.stage === 'done') continue;
      // Keep the longest operation visible while faster workers finish.
      if (!current || frame.started < current.started) current = frame;
    }
    publish({ done, total, running, current, stopped });
  }
  update();
  return {
    start(lane: number, name: string, id: string) {
      lanes.set(lane, { name, id, stage: null, fraction: 0, credit: 0, started: performance.now() });
      update();
    },
    event(e: Record<string, unknown>) {
      if (e.event !== 'progress') return;
      for (const [lane, frame] of lanes) {
        if (frame.id !== e.progress_id || frame.stage === 'done') continue;
        const stage = typeof e.stage === 'string' ? e.stage : frame.stage;
        const value = Number(e.fraction);
        const fraction = Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : frame.fraction;
        // Removal reports per operation, then rendering starts over at zero.
        // Reserve the second half for rendering and encoding in those frames.
        const part = stage === 'retouch_smart' || stage === 'retouch' ? fraction / 2 : fraction;
        const credit = stage === 'done' ? 1 : Math.max(frame.credit, part);
        lanes.set(lane, { ...frame, stage, fraction, credit });
        update();
        return;
      }
    },
    settle(lane: number, cancelled: boolean) {
      lanes.delete(lane);
      if (!cancelled) done++;
      update();
    },
    finish(stopped: boolean) {
      lanes.clear();
      update(stopped);
    },
  };
}
