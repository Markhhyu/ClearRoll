// keys.ts — the window's keyboard: Ctrl shortcuts (the menu's accelerators
// also land here in the browser build) and Capture One's single-key ones.
//
// AGENTS.md trap 32 / ARCHITECTURE §7.10: a single-key shortcut must never
// fire while a text field has focus. The single keys are therefore not menu
// accelerators at all (a GTK or Win32 accelerator would take the key before
// the field); they are handled here, behind `isTypingKey`, which hands
// characters, arrows and delete to a focused editable element. Ctrl/Alt
// combinations and Return/Enter/Esc/Tab are not typing keys.

import { makePair, setAdjustments, setGeometry, selectRelative, setOriginal, setTool, toggleCompare, undo, redo, zoomStep, zoomTo, zoomToFit, currentFitZoom, copySettings, pasteSettings, selectAllFrames, removeSelectedFrames, sessionStore, setPages, applyCrop, cancelCrop, clearRetouchDraft, setRetouchActive, cycleReviewLights, restoreReviewLights, toggleClippingWarnings, toggleMaskOverlay } from '../state/session';
import { BRUSH_RADIUS_MIN, BRUSH_SLIDER_MAX } from '@shared/localAdjust';
import { turned } from '@shared/geometry';
import { openDialog, openFilesDialog, openExport, restartHost } from './actions';
import { settingsStore } from '../state/settings';
import { platform } from '../platform';
import { flowStore, visibleStrip } from '../state/photoFlow';
import { libraryStore, setFlag, setRating } from '../state/library';

export interface KeyLike {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  target: EventTarget | null;
}

export function isEditable(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  if (!el || typeof el.tagName !== 'string') return false;
  if (el.isContentEditable) return true;
  if (el.tagName === 'TEXTAREA' || el.tagName === 'SELECT') return true;
  if (el.tagName === 'INPUT') {
    const type = ((el as HTMLInputElement).type || 'text').toLowerCase();
    return !['checkbox', 'radio', 'button', 'range', 'submit', 'reset', 'color', 'file'].includes(type);
  }
  return false;
}

/** The guard: true when the key belongs to a focused text field. */
export function isTypingKey(e: KeyLike): boolean {
  if (!isEditable(e.target)) return false;
  if (e.ctrlKey || e.metaKey) return false;
  if (['Enter', 'Escape', 'Tab'].includes(e.key)) return false;
  return true;
}

type Action = () => void;

/** Develop is a single-photo view. Batch marking belongs to the grid. */
function markTargets(): string[] {
  const s = sessionStore.getState();
  return s.selection ? visibleStrip([{ path: s.selection }]) : [];
}

/** Step active local-mask brush radius with `[` / `]` without triggering a GPU render. */
function stepActiveBrushRadius(factor: number): void {
  const s = sessionStore.getState();
  const id = s.brushMaskId;
  if (!id) return;
  const target = (s.sidecar.adjustments.local ?? []).find((l) => l.id === id);
  if (!target || (target.kind !== 'brush' && target.kind !== 'subject')) return;
  const clampR = (r: number) => Math.min(BRUSH_SLIDER_MAX, Math.max(BRUSH_RADIUS_MIN, r));
  if (target.kind === 'subject') {
    const next = clampR((target.brushRadius ?? 0.015) * factor);
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === id ? { ...l, brushRadius: next } : l)),
    }), { coalesce: true, render: false });
  } else {
    const next = clampR((target.radius ?? 0.03) * factor);
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === id ? { ...l, radius: next } : l)),
    }), { coalesce: true, render: false });
  }
}

/** The shortcut table. Keys are `[ctrl+][alt+][shift+]<key>` with `key` lower-cased. */
export function shortcutTable(): Record<string, Action> {
  const geo = (fn: Parameters<typeof setGeometry>[0]) => () => setGeometry(fn);
  return {
    // Ctrl (Cmd on a Mac keyboard) — also menu accelerators in the app.
    'ctrl+o': () => void openDialog(),
    'ctrl+shift+o': () => void openFilesDialog(),
    'ctrl+q': () => void platform().closeWindow(),
    'ctrl+e': openExport,
    'ctrl+j': () => void makePair(),
    'ctrl+z': undo,
    'ctrl+shift+z': redo,
    'ctrl+y': redo,
    'ctrl+shift+c': copySettings,
    'ctrl+shift+v': () => void pasteSettings(),
    'ctrl+a': selectAllFrames,
    'ctrl+=': () => zoomStep(1, currentFitZoom),
    'ctrl++': () => zoomStep(1, currentFitZoom),
    'ctrl+-': () => zoomStep(-1, currentFitZoom),
    'ctrl+0': zoomToFit,
    'ctrl+b': () => {
      const s = settingsStore.getState();
      const c = !(s.leftCollapsed && s.rightCollapsed);
      s.set('leftCollapsed', c);
      s.set('rightCollapsed', c);
    },
    'ctrl+shift+f': () => settingsStore.getState().set('filmstripCollapsed', !settingsStore.getState().filmstripCollapsed),
    'ctrl+shift+b': () => setAdjustments((a) => ({ ...a, enabled: !a.enabled })),
    'ctrl+alt+[': geo((g) => turned(g, -1)),
    'ctrl+alt+]': geo((g) => turned(g, 1)),
    'ctrl+alt+r': () => void restartHost(),
    'ctrl+,': () => setPages({ settingsOpen: true }),
    'ctrl+h': () => setPages({ historyOpen: !sessionStore.getState().historyOpen }),
    '?': () => setPages({ shortcutsOpen: !sessionStore.getState().shortcutsOpen }),
    'ctrl+/': () => setPages({ shortcutsOpen: !sessionStore.getState().shortcutsOpen }),
    f11: () => void platform().toggleFullscreen(),
    // Star / flag / colour marks on the filmstrip (same catalog the Library
    // writes). Numbers, P/X/U are otherwise unused in the editor.
    '0': () => void setRating(0, markTargets()),
    '1': () => void setRating(1, markTargets()),
    '2': () => void setRating(2, markTargets()),
    '3': () => void setRating(3, markTargets()),
    '4': () => void setRating(4, markTargets()),
    '5': () => void setRating(5, markTargets()),
    p: () => void setFlag('pick', markTargets()),
    x: () => void setFlag('reject', markTargets()),
    u: () => void setFlag('none', markTargets()),
    // Capture One's single keys.
    v: () => setTool('select'),
    h: () => setTool('hand'),
    c: () => setTool(sessionStore.getState().tool === 'crop' ? 'select' : 'crop'),
    enter: () => { if (sessionStore.getState().tool === 'crop') applyCrop(); },
    y: toggleCompare,
    l: cycleReviewLights,
    j: toggleClippingWarnings,
    o: toggleMaskOverlay,
    ',': zoomToFit,
    '.': () => zoomTo(1),
    '[': () => stepActiveBrushRadius(0.8),
    ']': () => stepActiveBrushRadius(1.25),
    arrowleft: () => selectRelative(-1),
    arrowright: () => selectRelative(1),
    // The picked frames leave the roll (Lightroom's Delete; the file stays).
    // Only from the plain editor: not mid-crop, mid-pick, mid-mask or while placing a pair.
    delete: () => {
      const s = sessionStore.getState();
      if (s.tool === 'select' && !s.pairPlacing && !s.shapeMaskId && !s.brushMaskId && !s.retouchActive) {
        void removeSelectedFrames();
      }
    },
    escape: () => {
      const s = sessionStore.getState();
      if (s.exportOpen && !s.batchExporting) setPages({ exportOpen: false });
      else if (s.settingsOpen) setPages({ settingsOpen: false });
      else if (s.aboutOpen) setPages({ aboutOpen: false });
      else if (s.shortcutsOpen) setPages({ shortcutsOpen: false });
      else if (s.historyOpen) setPages({ historyOpen: false });
      else if (s.tool === 'crop') cancelCrop();
      else if (s.tool === 'neutral' || s.tool === 'layer2-neutral' || s.pairPlacing || s.shapeMaskId || s.brushMaskId) setTool('select');
      else if (s.retouchActive && !s.retouchBusy) {
        if (s.retouchDraft.strokes.length > 0) clearRetouchDraft();
        else setRetouchActive(false);
      }
      else if (s.reviewLights !== 'on') restoreReviewLights();
      else setOriginal(false);
    },
  };
}

export function chord(e: KeyLike): string {
  const k = e.key.toLowerCase();
  return (e.ctrlKey || e.metaKey ? 'ctrl+' : '') + (e.altKey ? 'alt+' : '') + (e.shiftKey && k.length > 1 ? 'shift+' : e.shiftKey && /[a-z]/.test(k) ? 'shift+' : '') + k;
}

/** Windows: WebView2 owns keyboard input; native menu entries remain clickable. */
export function webviewOwnsMenuKeys(userAgent = navigator.userAgent): boolean {
  return /Windows/i.test(userAgent);
}

const LIBRARY_GLOBAL_CHORDS = new Set([
  'ctrl+q', 'ctrl+,', 'f11', 'ctrl+/', 'ctrl+o', 'ctrl+shift+o', 'ctrl+alt+r',
]);

export function installKeys(menuOwns: Set<string> = new Set()): () => void {
  const table = shortcutTable();
  const onKey = (e: KeyboardEvent) => {
    if (isTypingKey(e) || flowStore.getState().open) return;
    // The native menu's accelerators: the menu runs them, not this handler.
    if (menuOwns.has(chord(e))) return;
    // Pages over the editor take only their own keys (and Escape).
    const s = sessionStore.getState();
    const c = chord(e);
    if (e.repeat && (c === 'l' || c === 'j' || c === 'o')) return;
    const modalOpen = s.exportOpen || s.settingsOpen || s.aboutOpen || s.shortcutsOpen || s.historyOpen;
    // LibraryView owns its own keyboard shortcuts (0-5, P/X/U, Delete, arrows,
    // Ctrl+A, Escape). Never leak editor shortcuts onto the hidden Develop frame.
    if (libraryStore.getState().open) {
      if (modalOpen && c === 'escape') {
        e.preventDefault();
        table.escape?.();
        return;
      }
      if (!LIBRARY_GLOBAL_CHORDS.has(c)) return;
    }
    if (modalOpen && c !== 'escape' && c !== '?' && c !== 'ctrl+/' && !c.startsWith('ctrl+')) return;
    if (s.batchExporting && c !== 'f11') return;
    // A held Delete must not empty the roll one frame per repeat.
    if (e.repeat && c === 'delete') { e.preventDefault(); return; }
    // Text editing shortcuts belong to the focused field, not the photograph.
    if (isEditable(e.target) && ['ctrl+a', 'ctrl+c', 'ctrl+v', 'ctrl+x', 'ctrl+z', 'ctrl+shift+z', 'ctrl+y'].includes(c)) return;
    const a = table[c];
    if (a) {
      e.preventDefault();
      a();
    }
  };
  window.addEventListener('keydown', onKey);
  return () => window.removeEventListener('keydown', onKey);
}
