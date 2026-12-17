import type { DisplayImage } from '@shared/displayImage';
import { platform } from '../platform';
import type { ViewState } from './view';

export const elapsed = (start: number) => Math.round((performance.now() - start) * 10) / 10;
type Source = 'engine' | 'camera-preview' | 'film-cache' | 'source-cache';
type Trace = {
  generation: number; index: number; origin: 'select' | 'develop'; started: number;
  status: 'pending' | 'superseded' | 'selected' | 'failed' | 'reused' | 'cleared';
  selectedMs?: number; developStarted?: number; openCallMs?: number; originalMs?: number;
  saveMs?: number; draftMs?: number; prepareMs?: number; closeMs?: number; queuedMs?: number;
  staged?: boolean; prefetchHit?: boolean; prefetchMs?: number; bayerReused?: boolean; decodeMs?: number; upgradeMs?: number;
  visibleMs?: number; drawMs?: number; drawSource?: Source;
  engineMs?: number; engineDrawMs?: number;
  zoomMs?: number; detailDrawMs?: number; detailWidth?: number; detailHeight?: number;
};

/** Only the current editor and pending draft need identities. History never
 * retains file names, session handles, images or their backing buffers. */
export class FrameNavigation {
  private readonly history: Trace[] = [];
  private dropped = 0;
  private readonly pixels = new WeakMap<DisplayImage, { trace: Trace; source: Source; full: boolean }>();
  private displayed: { generation: number; source: Source } | null = null;
  pending: { path: string; trace: Trace; view: ViewState } | null = null;
  active: { path: string; trace: Trace; session?: string } | null = null;

  begin(path: string, index: number, generation: number, origin: Trace['origin'] = 'select') {
    this.abort('superseded');
    const trace: Trace = { generation, index, origin, started: performance.now(), status: 'pending' };
    if (this.history.length === 128) { this.history.shift(); this.dropped++; }
    this.history.push(trace);
    this.pending = { path, trace, view: { fit: true, zoom: 1, cx: 0.5, cy: 0.5 } };
    return trace;
  }

  abort(reason: 'failed' | 'superseded' | 'cleared') {
    if (this.pending) this.pending.trace.status = reason;
    this.pending = null;
  }

  clear() {
    this.abort('cleared');
    this.active = null;
    this.displayed = null;
  }

  commit() {
    const { path, trace, view } = this.pending!;
    trace.selectedMs = elapsed(trace.started);
    trace.status = 'selected';
    this.active = { path, trace };
    this.displayed = null;
    this.pending = null;
    return view;
  }

  reuse(index: number, generation: number, path: string) {
    const trace = this.begin(path, index, generation);
    trace.status = 'reused';
    trace.selectedMs = elapsed(trace.started);
    this.pending = null;
  }

  viewChange(change: Partial<ViewState>) {
    const trace = this.pending?.trace ?? this.active?.trace;
    if (trace && change.fit === false && change.zoom === 1 && trace.zoomMs === undefined)
      trace.zoomMs = elapsed(trace.started);
    if (!this.pending) return false;
    Object.assign(this.pending.view, change);
    return true;
  }

  publish(image: DisplayImage, source: Source, full = false) {
    const active = this.active;
    if (!active) return;
    const { trace } = active;
    this.pixels.set(image, { trace, source, full });
    if (trace.visibleMs !== undefined) return;
    trace.visibleMs = elapsed(trace.started);
    platform().log('info', `session: preview_visible ${JSON.stringify({ event: 'committed', source, total_ms: trace.visibleMs })}`);
  }

  engine(sid: string, image: DisplayImage, renderMs: number, display: string, full: boolean) {
    if (this.active?.session !== sid) return;
    this.publish(image, 'engine', full);
    const { trace } = this.active;
    if (trace.engineMs !== undefined) return;
    trace.engineMs = elapsed(trace.started);
    platform().log('info', `session: first_view ${JSON.stringify({ event: 'committed', origin: trace.origin,
      total_ms: trace.engineMs, develop_ms: trace.developStarted === undefined ? null : elapsed(trace.developStarted),
      open_call_ms: trace.openCallMs, render_call_ms: Math.round(renderMs * 10) / 10,
      original_thumbnail_ms: trace.originalMs ?? null, original_thumbnail_pending: trace.originalMs === undefined,
      width: image.width, height: image.height, display })}`);
  }

  // A submitted draw is observable. Monitor presentation needs external measurement.
  draw(image: DisplayImage, nativePrint: boolean) {
    const owner = this.pixels.get(image);
    if (!owner || owner.trace !== this.active?.trace) return;
    const { trace, source } = owner;
    if (this.displayed?.generation !== trace.generation || this.displayed.source !== source)
      this.displayed = { generation: trace.generation, source };
    if (trace.drawMs === undefined && trace.visibleMs !== undefined) {
      trace.drawSource = source;
      trace.drawMs = elapsed(trace.started);
      platform().log('info', `session: preview_visible ${JSON.stringify({ event: 'draw_submitted', source,
        total_ms: trace.drawMs, commit_to_draw_ms: trace.drawMs - trace.visibleMs })}`);
    }
    if (source !== 'engine') return;
    if (trace.engineDrawMs === undefined && trace.engineMs !== undefined) {
      trace.engineDrawMs = elapsed(trace.started);
      platform().log('info', `session: first_view ${JSON.stringify({ event: 'draw_submitted', origin: trace.origin,
        total_ms: trace.engineDrawMs, commit_to_draw_ms: trace.engineDrawMs - trace.engineMs })}`);
    }
    if (nativePrint && owner.full && trace.zoomMs !== undefined && trace.detailDrawMs === undefined) {
      trace.detailDrawMs = elapsed(trace.started);
      trace.detailWidth = image.width;
      trace.detailHeight = image.height;
    }
  }

  snapshot() {
    return { dropped: this.dropped, pending: this.pending?.trace.generation ?? null,
      active: this.active?.trace.generation ?? null,
      displayed: this.displayed && { ...this.displayed },
      entries: this.history.map((trace) => ({ ...trace })) };
  }
}
