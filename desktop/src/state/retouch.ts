// retouch.ts — non-destructive pre-film object removal store slice & actions.
// Uses multi-stroke paint -> explicit Apply UX on single-photo sessions.

import {
  createRetouchOp,
  isSampledRetouch,
  wireRetouchOps,
  type RetouchMode,
  type RetouchOp,
  type RetouchStroke,
} from '@shared/retouch';
import type { Sidecar } from '@shared/sidecar';
import { t } from '../i18n';
import { HostCallError, hostPort } from '../ports/host';

export interface RetouchDraft {
  mode: RetouchMode;
  source?: [number, number] | undefined;
  pickSource?: boolean | undefined;
  spotPreview?: boolean | undefined;
  radius: number;
  feather: number;
  erase: boolean;
  protectSubject: boolean;
  strokes: RetouchStroke[];
}

export interface RetouchProgress {
  fraction: number;
  stage: string;
}

export interface RetouchState {
  retouchActive: boolean;
  retouchDraft: RetouchDraft;
  retouchBusy: boolean;
  retouchProgress: RetouchProgress | null;
  retouchActiveProgressId: string | null;
  retouchError: string | null;
  retouchHighlightId: string | null;
}

export const RETOUCH_DRAFT_DEFAULT: RetouchDraft = {
  mode: 'fast',
  radius: 0.03,
  feather: 0.25,
  erase: false,
  protectSubject: false,
  strokes: [],
};

export const RETOUCH_INITIAL: RetouchState = {
  retouchActive: false,
  retouchDraft: { ...RETOUCH_DRAFT_DEFAULT, strokes: [] },
  retouchBusy: false,
  retouchProgress: null,
  retouchActiveProgressId: null,
  retouchError: null,
  retouchHighlightId: null,
};

interface RetouchHostContext {
  selection: string | null;
  engineSession: string | null;
  pair: unknown;
  sidecar: Sidecar;
  batchExporting: boolean;
}

interface RetouchDeps {
  get(): RetouchState & RetouchHostContext;
  set(patch: Partial<RetouchState & RetouchHostContext> & { showingOriginal?: boolean; comparing?: boolean; status?: string }): void;
  pushUndo(): void;
  scheduleSave(): void;
  requestPrint(): void;
  invalidateView(): void;
  clearMaskEditing(): void;
  selectTool(): void;
  ensureFullEraseSource(session: string): Promise<void>;
  onRetouchApplied?: () => void;
  translateMessage(msg: string): string;
}

export function createRetouchActions(deps: RetouchDeps) {
  let activeOpToken = 0;
  let preparingToken = 0;

  function operationCurrent(token: number, session: string, selection: string): boolean {
    const cur = deps.get();
    if (token !== activeOpToken || !cur.retouchBusy) return false;
    if (cur.engineSession === session && cur.selection === selection) return true;
    deps.set({ retouchBusy: false, retouchProgress: null, retouchActiveProgressId: null });
    return false;
  }

  function errorText(e: unknown): string {
    if (e instanceof HostCallError) return `${deps.translateMessage(e.message)} (${e.code})`;
    if (e instanceof Error) return deps.translateMessage(e.message);
    return String(e);
  }

  function setRetouchActive(active: boolean): void {
    const s = deps.get();
    if (active) {
      if (s.pair || !s.selection || !s.engineSession || s.batchExporting) return;
      if (s.retouchActive) return;
      deps.clearMaskEditing();
      deps.selectTool();
      deps.set({ retouchActive: true, showingOriginal: false, comparing: false, retouchError: null });
      if (!s.sidecar.noFilm) {
        deps.invalidateView();
        deps.requestPrint();
      }
    } else if (s.retouchActive) {
      deps.set({
        retouchActive: false,
        retouchDraft: { ...s.retouchDraft, pickSource: false, spotPreview: false },
        retouchError: null,
      });
      if (!s.sidecar.noFilm) {
        deps.invalidateView();
        deps.requestPrint();
      }
    }
  }

  function updateRetouchDraft(patch: Partial<Omit<RetouchDraft, 'strokes'>>): void {
    const s = deps.get();
    if (s.retouchBusy) return;
    deps.set({
      retouchDraft: { ...s.retouchDraft, ...patch },
      retouchError: null,
    });
  }

  function startRetouchDraftStroke(point: [number, number]): void {
    const s = deps.get();
    if (!s.retouchActive || s.retouchBusy || s.pair) return;
    if (isSampledRetouch(s.retouchDraft.mode) && !s.retouchDraft.source) return;
    const stroke: RetouchStroke = {
      points: [point],
      radius: s.retouchDraft.radius,
      ...(s.retouchDraft.erase ? { erase: true } : {}),
    };
    deps.set({
      retouchDraft: {
        ...s.retouchDraft,
        strokes: [...s.retouchDraft.strokes, stroke],
      },
      retouchError: null,
    });
  }

  function appendRetouchDraftPoint(point: [number, number]): void {
    const s = deps.get();
    if (!s.retouchActive || s.retouchBusy || !s.retouchDraft.strokes.length) return;
    const idx = s.retouchDraft.strokes.length - 1;
    const updated = s.retouchDraft.strokes.map((st, i) =>
      i === idx ? { ...st, points: [...st.points, point] } : st,
    );
    deps.set({
      retouchDraft: { ...s.retouchDraft, strokes: updated },
    });
  }

  function commitRetouchDraftStroke(stroke: RetouchStroke): void {
    const s = deps.get();
    if (!s.retouchActive || s.retouchBusy || s.pair || !stroke.points.length) return;
    if (isSampledRetouch(s.retouchDraft.mode) && !s.retouchDraft.source) return;
    deps.set({
      retouchDraft: {
        ...s.retouchDraft,
        strokes: [...s.retouchDraft.strokes, stroke],
      },
      retouchError: null,
    });
  }

  function undoRetouchDraftStroke(): void {
    const s = deps.get();
    if (s.retouchBusy || !s.retouchDraft.strokes.length) return;
    deps.set({
      retouchDraft: { ...s.retouchDraft, strokes: s.retouchDraft.strokes.slice(0, -1) },
      retouchError: null,
    });
  }

  function clearRetouchDraft(): void {
    const s = deps.get();
    if (s.retouchBusy) return;
    deps.set({
      retouchDraft: { ...s.retouchDraft, strokes: [] },
      retouchError: null,
    });
  }

  function setRetouchHighlight(id: string | null): void {
    if (deps.get().retouchHighlightId !== id) {
      deps.set({ retouchHighlightId: id });
    }
  }

  async function applyRetouchDraft(): Promise<void> {
    const s = deps.get();
    if (s.retouchBusy || s.pair || !s.selection || !s.engineSession || s.batchExporting) return;
    if (!s.retouchDraft.strokes.some((st) => !st.erase)) {
      deps.set({ retouchError: t('retouch.paintOverAnObjectBeforeApplyingRemoval') });
      return;
    }
    const sampled = isSampledRetouch(s.retouchDraft.mode);
    if (sampled && !s.retouchDraft.source) {
      deps.set({ retouchError: t('retouchSection.pickSource') });
      return;
    }
    const status = sampled
      ? t('retouch.applyingSampledBrush')
      : t('retouch.removingBrushedArea');
    const existing = s.sidecar.retouch ?? [];
    const op = createRetouchOp({
      mode: s.retouchDraft.mode,
      ...(sampled && s.retouchDraft.source ? { source: s.retouchDraft.source } : {}),
      feather: s.retouchDraft.feather,
      protectSubject: s.retouchDraft.protectSubject,
      strokes: s.retouchDraft.strokes,
    });

    const token = ++activeOpToken;
    const progressId = `retouch-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
    deps.set({
      retouchBusy: true,
      retouchProgress: {
        fraction: 0,
        stage: s.retouchDraft.mode === 'smart'
          ? t('retouch.startingSmartRemoval')
          : status,
      },
      retouchActiveProgressId: progressId,
      retouchError: null,
      status,
    });
    const session = s.engineSession;
    const selection = s.selection;
    let unsubProgress: (() => void) | undefined;
    try {
      const api = hostPort();
      if (!api.retouchApply) {
        throw new Error(t('retouch.engineDoesNotSupportRetouchRemoval'));
      }
      if (!sampled) {
        preparingToken = token;
        await deps.ensureFullEraseSource(session);
        if (!operationCurrent(token, session, selection)) return;
        preparingToken = 0;
      }
      unsubProgress = api.onEvent?.((ev) => {
        if (ev.event !== 'progress' || ev.progress_id !== progressId) return;
        const curState = deps.get();
        if (curState.engineSession !== session || !curState.retouchBusy) return;
        const fraction = typeof ev.fraction === 'number' && Number.isFinite(ev.fraction) ? Math.max(0, Math.min(1, ev.fraction)) : 0;
        const stage = typeof ev.stage === 'string' && ev.stage.trim() ? ev.stage : '';
        deps.set({ retouchProgress: { fraction, stage } });
      });
      const [wireOp] = wireRetouchOps([op]);
      await api.retouchApply(session, wireOp!, wireRetouchOps(existing), progressId);
      const cur = deps.get();
      if (!operationCurrent(token, session, selection)) return;

      deps.pushUndo();
      const nextOps = [...(cur.sidecar.retouch ?? []), op];
      deps.set({
        sidecar: { ...cur.sidecar, retouch: nextOps },
        retouchDraft: { ...cur.retouchDraft, strokes: [] },
        retouchBusy: false,
        retouchProgress: null,
        retouchActiveProgressId: null,
        retouchError: null,
        status: sampled ? t('retouch.sampledBrushApplied') : t('retouch.objectRemovedNonDestructively'),
      });
      deps.onRetouchApplied?.();
      deps.scheduleSave();
      deps.invalidateView();
      deps.requestPrint();
    } catch (e) {
      if (token !== activeOpToken) return;
      const cur = deps.get();
      if (cur.engineSession === session && cur.selection === selection) {
        deps.set({
          retouchBusy: false,
          retouchProgress: null,
          retouchActiveProgressId: null,
          retouchError: errorText(e),
          status: t('retouch.retouchFailed'),
        });
      } else if (cur.retouchBusy) {
        deps.set({
          retouchBusy: false,
          retouchProgress: null,
          retouchActiveProgressId: null,
        });
      }
    } finally {
      if (preparingToken === token) preparingToken = 0;
      unsubProgress?.();
    }
  }

  async function commitOpsList(nextOps: RetouchOp[]): Promise<void> {
    const s = deps.get();
    if (s.retouchBusy || s.pair || !s.selection || !s.engineSession || s.batchExporting) return;
    const token = ++activeOpToken;
    const session = s.engineSession;
    const selection = s.selection;
    deps.set({ retouchBusy: true, retouchProgress: null, retouchActiveProgressId: null, retouchError: null });
    try {
      const api = hostPort();
      if (nextOps.some((op) => op.enabled && !isSampledRetouch(op.mode))) {
        await deps.ensureFullEraseSource(session);
        if (!operationCurrent(token, session, selection)) return;
      }
      await api.retouchSync?.(session, wireRetouchOps(nextOps));
      const cur = deps.get();
      if (!operationCurrent(token, session, selection)) return;

      deps.pushUndo();
      deps.set({
        sidecar: {
          ...cur.sidecar,
          ...(nextOps.length ? { retouch: nextOps } : { retouch: undefined }),
        },
        retouchBusy: false,
        retouchProgress: null,
        retouchActiveProgressId: null,
        retouchError: null,
      });
      deps.onRetouchApplied?.();
      deps.scheduleSave();
      deps.invalidateView();
      deps.requestPrint();
    } catch (e) {
      if (token !== activeOpToken) return;
      const cur = deps.get();
      if (cur.engineSession === session && cur.selection === selection) {
        deps.set({ retouchBusy: false, retouchProgress: null, retouchActiveProgressId: null, retouchError: errorText(e) });
      } else if (cur.retouchBusy) {
        deps.set({ retouchBusy: false, retouchProgress: null, retouchActiveProgressId: null });
      }
    }
  }

  async function cancelRetouch(): Promise<void> {
    const s = deps.get();
    if (!s.retouchBusy || !s.engineSession || !s.retouchActiveProgressId) return;
    // Before submission there is no host operation to cancel. Leave the shared
    // RAW decode running for preview, but never submit this pending brush.
    if (preparingToken && preparingToken === activeOpToken) {
      activeOpToken++;
      deps.set({ retouchBusy: false, retouchProgress: null, retouchActiveProgressId: null, status: '' });
      return;
    }
    try {
      await hostPort().cancel(s.engineSession, s.retouchActiveProgressId);
    } catch {
      /* best-effort cancel */
    }
  }

  async function regenerateRetouchOp(id: string): Promise<void> {
    const ops = deps.get().sidecar.retouch ?? [];
    const target = ops.find((o) => o.id === id);
    if (!target) return;
    let nextSeed = Math.floor(Math.random() * 0x7fffffff);
    if (nextSeed === target.seed) nextSeed = (nextSeed + 1) & 0x7fffffff;
    await commitOpsList(ops.map((o) => (o.id === id ? { ...o, enabled: true, seed: nextSeed } : o)));
  }

  async function toggleRetouchOp(id: string): Promise<void> {
    const ops = deps.get().sidecar.retouch ?? [];
    if (!ops.some((o) => o.id === id)) return;
    await commitOpsList(ops.map((o) => (o.id === id ? { ...o, enabled: !o.enabled } : o)));
  }

  async function deleteRetouchOp(id: string): Promise<void> {
    const ops = deps.get().sidecar.retouch ?? [];
    if (!ops.some((o) => o.id === id)) return;
    await commitOpsList(ops.filter((o) => o.id !== id));
  }

  async function clearAllRetouchOps(): Promise<void> {
    if (!(deps.get().sidecar.retouch?.length)) return;
    await commitOpsList([]);
  }

  return {
    setRetouchActive,
    updateRetouchDraft,
    startRetouchDraftStroke,
    appendRetouchDraftPoint,
    commitRetouchDraftStroke,
    undoRetouchDraftStroke,
    clearRetouchDraft,
    setRetouchHighlight,
    applyRetouchDraft,
    cancelRetouch,
    regenerateRetouchOp,
    toggleRetouchOp,
    deleteRetouchOp,
    clearAllRetouchOps,
  };
}
