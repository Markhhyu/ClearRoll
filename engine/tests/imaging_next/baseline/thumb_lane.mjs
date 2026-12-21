// Loaded only by the isolated Vite transform. A keeps the ordinary await and
// generation checks. B retains at most one active job and one pending ticket.
// No frame, mask, sidecar or URL is captured by a pending ticket.
export function lane({ get, scheduler, refresh, lookup, blocked, now = () => performance.now() }) {
  let b = false, active = 0, pending, epoch = 0, last, serial = 0, version;
  let stats, completedAt = 0;
  const reset = () => {
    version = get().thumbVersion;
    last = undefined;
    stats = { enqueued:0, started:0, committed:0, discarded:0, stale:0, revoked:0,
      errors:0, peak:0, waiting:0, merged:0, overlaps:0, wait:0, latency:0, worst:0, detached:0 };
  };
  reset();
  function cancel() {
    if (!b) return;
    epoch++;
    if (pending) {
      pending = undefined;
      stats.merged++;
      stats.discarded++;
    }
  }
  function current(t) {
    const s = get();
    return t.gen === scheduler.current && s.selection === t.path &&
      (!b || (t.sid === s.engineSession && t.epoch === epoch && t.id === serial && !blocked(s)));
  }
  async function run(t) {
    if (b && !current(t)) { stats.merged++; stats.discarded++; return; }
    stats.started++;
    stats.peak = Math.max(stats.peak, ++active);
    stats.wait += now() - t.at;
    try {
      await refresh(t);
      if (t.committed) {
        last = t;
        stats.committed++;
        const ms = now() - t.at;
        stats.latency += ms;
        stats.worst = Math.max(stats.worst, ms);
      } else if (t.failed || current(t)) stats.errors++;
      else stats.discarded++;
    } catch {
      stats.errors++;
    } finally {
      active--;
      completedAt = now();
      if (pending) {
        const next = pending;
        pending = undefined;
        void run(next);
      }
    }
  }
  function submit() {
    const s = get();
    const t = { gen:scheduler.current, path:s.selection, sid:s.engineSession, epoch, id:++serial, at:now() };
    stats.enqueued++;
    if (!b || !active) return run(t);
    if (pending) { stats.merged++; stats.discarded++; }
    pending = t;
    stats.waiting = 1;
  }
  const idle = () => !active && !pending && !scheduler.inFlight;
  async function drain() {
    const start = now();
    while (!idle()) {
      if (now() - start >= 15000) throw Error('drain timeout');
      await new Promise(resolve => setTimeout(resolve, 1));
    }
  }
  return {
    submit, cancel, current, idle, drain,
    get detached() { if (b) stats.detached++; return b; },
    admitted() { if (active) stats.overlaps++; },
    stale() { stats.stale++; },
    revoked() { stats.revoked++; },
    begin(mode) {
      if (!idle()) throw Error('not idle');
      reset();
      b = mode;
    },
    read() {
      if (!idle()) throw Error('early read');
      const url = last && current(last) && last.id === serial && lookup(last.path);
      return { b, stats:{ ...stats }, completedAt, url, delta:get().thumbVersion-version,
        generation:last?.gen, fresh:!!url && url === last.url };
    }
  };
}
