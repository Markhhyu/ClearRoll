// One shared print-cache reader. The slot belongs to the native request and
// JPEG encoder until they settle, even when their result is no longer wanted.
import { geometryInNegative, sourceGeometryFor } from '@shared/filmEdge';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { renderProcessVersion } from '@shared/sidecar';
import { makeThumbFromPrint, THUMB_EDGE } from '../image/thumbnail';
import { platform } from '../platform';
import { hostPort } from '../ports/host';
import { frameImages } from './frames';
import { renderScheduler as scheduler } from './renderScheduler';
import type { SessionState } from './session';
import { thumbs } from './thumbs';

interface Ticket {
  id: number;
  gen: number;
  epoch: number;
  sid: string;
  path: string;
  frame: number;
  at: number;
}

function blocked(s: SessionState) {
  return s.hostState.phase !== 'ready' || s.redecoding || s.batchExporting ||
    (s.tool === 'crop' && geometryInNegative(s.sidecar.params, s.gate, s.sidecar.noFilm));
}

const counters = () => ({
  enqueued: 0, started: 0, committed: 0, discarded: 0, stale: 0, revoked: 0,
  errors: 0, peak: 0, waiting: 0, merged: 0, overlaps: 0, wait: 0, latency: 0, worst: 0, detached: 0,
});

export function createPrintThumbnails(
  get: () => SessionState, notify: () => void,
  hostViews: () => boolean, versions: (s: SessionState) => readonly number[],
) {
  // imageVersion also advances when the *original* arrives. Bind to the
  // actual print instead, without pinning a pixel buffer in the queued job.
  const frames = new WeakMap<object, number>();
  let serial = 0, epoch = 0, frameId = 0;
  let active: Ticket | undefined, pending: Ticket | undefined;
  let interrupted: Ticket | undefined;
  let last: Ticket | undefined, lastUrl: string | undefined;
  let detached = true;
  let stats = counters(), completedAt = 0, version = get().thumbVersion;

  function current(t: Ticket) {
    const s = get();
    return t.epoch === epoch && t.id === serial && t.gen === scheduler.current &&
      s.engineSession === t.sid && s.selection === t.path && !blocked(s) &&
      !!frameImages.print && frames.get(frameImages.print) === t.frame;
  }

  function dropPending() {
    if (!pending) return;
    pending = undefined;
    stats.merged++;
    stats.discarded++;
  }

  function cancel() {
    interrupted = undefined;
    epoch++;
    dropPending();
    last = lastUrl = undefined;
  }

  function changed(s: SessionState, prev: SessionState) {
    if (s.selection !== prev.selection || s.engineSession !== prev.engineSession ||
        s.sidecar.noFilm !== prev.sidecar.noFilm || s.retouchActive !== prev.retouchActive ||
        s.sidecar.processVersion !== prev.sidecar.processVersion || blocked(s)) cancel();
  }

  thumbs.onInvalidate?.(path => {
    if (path === undefined || path === get().selection) cancel();
  });

  function fail(t: Ticket) {
    if (!current(t)) { stats.discarded++; return; }
    stats.errors++;
    // Neither propagate to the canvas nor log a native error with a path.
    if (stats.errors === 1 || stats.errors % 100 === 0) {
      try { platform().log('warn', 'session: print thumbnail unavailable'); } catch { /* teardown */ }
    }
  }

  async function run(t: Ticket) {
    if (!current(t)) { stats.merged++; stats.discarded++; return; }
    active = t;
    stats.started++;
    stats.peak = 1;
    stats.wait += performance.now() - t.at;
    try {
      const s = get();
      const geometry = sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, s.sidecar.noFilm);
      // The strip applies orientation and crop once. Never use a cropped
      // display view when the host provides an uncropped print-cache view.
      const image = hostViews() ? await hostPort().renderView(t.sid, frameImages.print!.tier, {
        process_version: renderProcessVersion(s.sidecar, versions(s)),
        cache_display_frame: false,
        ...(s.sidecar.noFilm ? { no_film: true } : {}),
        adjustments: s.sidecar.adjustments, geometry: GEOMETRY_DEFAULT,
        source_geometry: geometry ?? GEOMETRY_DEFAULT,
        display: 'srgb', generation: t.gen, long_edge: THUMB_EDGE, format: 'rgba8',
      }) : frameImages.print!;
      if (!current(t)) { stats.discarded++; return; }
      const url = await makeThumbFromPrint(image);
      if (!url) { fail(t); return; }
      if (!current(t)) {
        stats.discarded++;
        stats.stale++;
        URL.revokeObjectURL(url);
        stats.revoked++;
        return;
      }
      last = t;
      lastUrl = url;
      thumbs.setPrint(t.path, url, !!geometry);
      notify();
      stats.committed++;
      const elapsed = performance.now() - t.at;
      stats.latency += elapsed;
      stats.worst = Math.max(stats.worst, elapsed);
    } catch {
      fail(t);
    } finally {
      completedAt = performance.now();
      active = undefined;
      const next = pending;
      pending = undefined;
      if (next) void run(next);
    }
  }

  function submit(gen: number, sid: string) {
    const s = get(), image = frameImages.print;
    if (!s.selection || !image || s.engineSession !== sid || scheduler.current !== gen || blocked(s)) return;
    if (!frames.has(image)) frames.set(image, ++frameId);
    const t = { id: ++serial, epoch, gen, sid, path: s.selection, frame: frames.get(image)!, at: performance.now() };
    stats.enqueued++;
    if (detached) stats.detached++;
    if (!active) {
      const job = run(t);
      if (!detached) return job;
    } else {
      dropPending();
      pending = t;
      stats.waiting = 1;
    }
  }

  const idle = () => !active && !pending && !scheduler.inFlight;
  return {
    submit, cancel, changed, idle,
    suspend() {
      const t = pending ?? active;
      if (!t || !current(t)) return;
      cancel();
      interrupted = { ...t, epoch };
    },
    restore() {
      const t = interrupted;
      interrupted = undefined;
      if (t && current(t)) submit(t.gen, t.sid);
    },
    admitted() { if (active) stats.overlaps++; },
    snapshot: () => ({ ...stats, background: detached, active: Number(!!active), pending: Number(!!pending) }),
    // Same-build research control. The normal desktop never switches modes.
    begin(background: boolean) {
      if (!idle()) throw Error('Print thumbnail still busy');
      cancel();
      version = get().thumbVersion;
      stats = counters();
      completedAt = 0;
      detached = background;
    },
    read() {
      if (!idle()) throw Error('Print thumbnail still busy');
      const url = last && current(last) && thumbs.peekPrint(last.path);
      return { b: detached, stats: { ...stats }, completedAt, url, delta: get().thumbVersion - version,
        generation: last?.gen, fresh: !!url && url === lastUrl };
    },
  };
}
