// renderScheduler.ts — the render queue's clock, out of the session store.
//
// Owns deferred foreground renders and admission of the single background
// embedded-preview worker. A new edit invalidates obsolete frames and
// preempts import work before more thumbnails can reach the host.

import { PreviewQueue, type PreviewRunner } from './previewQueue';

type Timer = ReturnType<typeof setTimeout>;

export const FULL_DELAY_MS = 400;
export const PAIR_DELAY_MS = 280;
export const LOCAL_FULL_DELAY_MS = 5000;
export const REDECODE_DELAY_MS = 350;
export const ZOOM_DETAIL_DELAY_MS = 160;
const PREVIEW_IDLE_DELAY_MS = 1200;
export const IMPORT_PREVIEW_LONG_EDGE = 2048;
export const IMPORT_PREVIEW_MAX_BYTES = IMPORT_PREVIEW_LONG_EDGE ** 2 * 4; // RGBA8, 16 MiB of output pixels

export class RenderScheduler {
  private generation = 0;
  private originalGen = 0;
  private neutralGen = 0;
  private decodeTimer: Timer | null = null;
  private fullTimer: Timer | null = null;
  private pairTimer: Timer | null = null;
  private localFullTimer: Timer | null = null;
  private zoomDetailTimer: Timer | null = null;
  private localEditUntil = 0;
  private previewIdleTimer: Timer | null = null;
  private importPreviews: PreviewQueue | null = null;
  /** A render request is on the wire; a second one would queue behind it. */
  inFlight = false;

  get current(): number {
    return this.generation;
  }

  /** Exactly one background import lane. The queue owns its active slot
   * until the host request settles, including after abort. */
  createImportPreviewQueue(run: PreviewRunner): PreviewQueue {
    if (this.importPreviews) throw new Error('Import preview queue is already configured');
    this.importPreviews = new PreviewQueue(run);
    this.importPreviews.setForegroundBusy(true);
    return this.importPreviews;
  }

  private clearPreviewIdleTimer(): void {
    if (this.previewIdleTimer !== null) clearTimeout(this.previewIdleTimer);
    this.previewIdleTimer = null;
  }

  foregroundWork(): void {
    this.clearPreviewIdleTimer();
    this.importPreviews?.setForegroundBusy(true);
  }

  /** Current editor/host state is checked at the end of the quiet window,
   * not captured when the timer is armed. */
  resumePreviewsWhenIdle(canResume: () => boolean, onResume?: () => void, canPrebuild = () => true): void {
    this.clearPreviewIdleTimer();
    this.previewIdleTimer = setTimeout(() => {
      this.previewIdleTimer = null;
      if (this.inFlight || this.decodePending() || !canResume()) return;
      if (canPrebuild()) this.importPreviews?.setForegroundBusy(false);
      onResume?.();
    }, PREVIEW_IDLE_DELAY_MS);
  }

  isCurrent(gen: number): boolean {
    return gen === this.generation;
  }

  /** The decoded-source preview has its own generation. */
  get currentOriginal(): number {
    return this.originalGen;
  }

  bumpOriginal(): number {
    return ++this.originalGen;
  }

  isCurrentOriginal(gen: number): boolean {
    return gen === this.originalGen;
  }

  /** The neutral picker has its own generation. */
  get currentNeutral(): number {
    return this.neutralGen;
  }

  bumpNeutral(): number {
    return ++this.neutralGen;
  }

  isCurrentNeutral(gen: number): boolean {
    return gen === this.neutralGen;
  }

/** Every fresh edit invalidates whatever is already on the wire. */
  invalidate(): number {
    return ++this.generation;
  }

  clearFull(): void {
    if (this.fullTimer) clearTimeout(this.fullTimer);
    this.fullTimer = null;
  }

  clearPair(): void {
    if (this.pairTimer) clearTimeout(this.pairTimer);
    this.pairTimer = null;
  }

  clearZoomDetail(): void {
    if (this.zoomDetailTimer) clearTimeout(this.zoomDetailTimer);
    this.zoomDetailTimer = null;
  }

  zoomDetailPending(): boolean {
    return this.zoomDetailTimer !== null;
  }

  /** Coalesces rapid wheel/pinch zoom changes before requesting high-detail host frames. */
  scheduleZoomDetail(run: () => void): () => void {
    this.clearZoomDetail();
    const timer = setTimeout(() => {
      this.zoomDetailTimer = null;
      run();
    }, ZOOM_DETAIL_DELAY_MS);
    this.zoomDetailTimer = timer;
    // A pointer release can only flush its own, still-pending move.
    return () => {
      if (this.zoomDetailTimer !== timer) return;
      this.clearZoomDetail();
      run();
    };
  }

  /** The re-decode debounce: one decode queued, replaced by a newer edit. */
  scheduleDecode(run: () => void): void {
    this.clearDecode();
    this.decodeTimer = setTimeout(() => {
      this.decodeTimer = null;
      run();
    }, REDECODE_DELAY_MS);
  }

  clearDecode(): void {
    if (this.decodeTimer) clearTimeout(this.decodeTimer);
    this.decodeTimer = null;
  }

  /** The timer fired; the decode is running now. */
  decodeStarted(): void {
    this.decodeTimer = null;
  }

  decodePending(): boolean {
    return this.decodeTimer !== null;
  }

  /** A newer edit: drop every queued print, then invalidate the wire. */
  cancelQueued(): number {
    this.clearFull();
    this.clearPair();
    return this.invalidate();
  }

  pairPending(): boolean {
    return this.pairTimer !== null;
  }

  /** The quiet full frame; replacing an earlier timer keeps one in flight. */
  scheduleFull(run: (gen: number) => void, gen = this.generation, releasedAt?: number): void {
    this.clearFull();
    const elapsed = releasedAt === undefined ? 0 : Math.max(0, performance.now() - releasedAt);
    this.fullTimer = setTimeout(() => {
      this.fullTimer = null;
      run(gen);
    }, Math.max(0, FULL_DELAY_MS - elapsed));
  }

  schedulePair(run: () => void): void {
    this.clearPair();
    this.pairTimer = setTimeout(() => {
      this.pairTimer = null;
      run();
    }, PAIR_DELAY_MS);
  }

  get localEditActive(): boolean {
    return Date.now() < this.localEditUntil;
  }

  /** End an active interactive slider hold so the quiet full frame can settle promptly. */
  clearLocalFull(): void {
    if (this.localFullTimer) clearTimeout(this.localFullTimer);
    this.localFullTimer = null;
    this.localEditUntil = 0;
  }

  /** Hold the full frame until a local mask edit has been quiet for a while. */
  scheduleLocalFull(run: () => void): void {
    this.localEditUntil = Date.now() + LOCAL_FULL_DELAY_MS;
    if (this.localFullTimer) clearTimeout(this.localFullTimer);
    this.localFullTimer = setTimeout(() => {
      this.localFullTimer = null;
      this.localEditUntil = 0;
      run();
    }, LOCAL_FULL_DELAY_MS);
  }
}

export const renderScheduler = new RenderScheduler();
