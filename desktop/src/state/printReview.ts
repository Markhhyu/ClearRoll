import type { DisplayRender } from '@shared/displayImage';
import { jsonEqual } from '@shared/params';
import type { Sidecar } from '@shared/sidecar';
import { decodeWire, isRawPath } from '@shared/whiteBalance';
import { frameImages } from './frames';
import { renderScheduler } from './renderScheduler';
import type { SessionState } from './session';
import { detailFor, needsDetail } from './viewportDetail';

// A host result and its canvas submission are distinct. Remember only the
// receipt, never a strong reference to another large image or its session.
type Receipt = { sid: string; path: string | null; generation: number };
const committed = new WeakMap<DisplayRender, Receipt>();
let displayed: Receipt | undefined;

export function commitPrint(image: DisplayRender, sid: string, path: string | null) {
  committed.set(image, { sid, path, generation: renderScheduler.current });
}

export function notePrintDrawn(image: DisplayRender | null) {
  displayed = image ? committed.get(image) : undefined;
}

function current(receipt: Receipt | undefined, s: SessionState) {
  return !!receipt && receipt.sid === s.engineSession && receipt.path === s.selection &&
    receipt.generation === renderScheduler.current;
}

export function isCurrentPrint(image: DisplayRender, s: SessionState) {
  return current(committed.get(image), s);
}

/** Called once per explicit quick export. A new preview must never resume
 * an export that was declined while the old one was still on screen. */
export function canConfirmPrint(s: SessionState, decoded: string | null, applied: Sidecar['retouch'] | null) {
  if (!s.selection || !s.engineSession || s.developing || s.redecoding || s.nativeSizePending ||
      s.badge !== 'full' || s.batchExporting || s.cropSnapshot || s.pairPlacing || s.showingOriginal ||
      s.comparing || s.tool === 'crop' || s.tool === 'neutral' || s.stalePacks.length ||
      renderScheduler.decodePending() || renderScheduler.pairPending() ||
      renderScheduler.zoomDetailPending() || !current(displayed, s)) return false;

  // A later film edit can draw successfully over an earlier decode or
  // unapplied patch. Compare source state only on confirmation, not on drag.
  if (!s.pair && (decoded !== JSON.stringify(decodeWire(s.sidecar.decode, isRawPath(s.selection))) ||
      applied === null || (applied !== s.sidecar.retouch &&
        !jsonEqual((applied ?? []).filter(op => op.enabled), (s.sidecar.retouch ?? []).filter(op => op.enabled))))) return false;

  // At 100% the settled image can be a native tile over an older fit frame.
  // Neither an off-screen tile nor the fallback underneath it confirms a draw.
  const base = frameImages.print;
  const tile = detailFor(base);
  if (tile) return !s.view.fit && s.view.zoom >= 1 && !needsDetail(s) && displayed === committed.get(tile.image);
  // Cropped film borders and hosts that retry without a tile use the whole frame.
  return !!base && displayed === committed.get(base);
}
