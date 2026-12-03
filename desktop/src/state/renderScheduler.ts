// renderScheduler.ts — the render queue's clock, out of the session store.
//
// Four things decide whether a frame is still wanted: a generation counter,
// the quiet-window timer for the full frame, the pair's deferred print, and
// the local-edit window that holds the full frame back while a mask slider
// moves. They live here together so a new edit can invalidate all of them
// with one call instead of three timers scattered through session.ts.

type Timer = ReturnType<typeof setTimeout>;

export const FULL_DELAY_MS = 400;
export const PAIR_DELAY_MS = 280;
export const LOCAL_FULL_DELAY_MS = 5000;
export const REDECODE_DELAY_MS = 350;

export class RenderScheduler {
  private generation = 0;
  private originalGen = 0;
  private neutralGen = 0;
  private decodeTimer: Timer | null = null;
  private fullTimer: Timer | null = null;
  private pairTimer: Timer | null = null;
  private localFullTimer: Timer | null = null;
  private localEditUntil = 0;
  /** A render request is on the wire; a second one would queue behind it. */
  inFlight = false;

  get current(): number {
    return this.generation;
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
  scheduleFull(run: (gen: number) => void, gen = this.generation): void {
    this.clearFull();
    this.fullTimer = setTimeout(() => {
      this.fullTimer = null;
      run(gen);
    }, FULL_DELAY_MS);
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
