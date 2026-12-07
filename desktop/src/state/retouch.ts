// retouch.ts — non-destructive pre-film object removal store slice & actions.
// Uses multi-stroke paint -> explicit Apply UX on single-photo sessions.

import {
  createRetouchOp,
  wireRetouchOps,
  type RetouchMode,
  type RetouchOp,
  type RetouchStroke,
} from '@shared/retouch';
import type { Sidecar } from '@shared/sidecar';
import { tz } from '../i18n';
import { HostCallError, hostPort } from '../ports/host';

export interface RetouchDraft {
  mode: RetouchMode;
  radius: number;
  feather: number;
  erase: boolean;
  protectSubject: boolean;
  strokes: RetouchStroke[];
}

export interface RetouchState {
  retouchActive: boolean;
  retouchDraft: RetouchDraft;
  retouchBusy: boolean;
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
  translateMessage(msg: string): string;
}

export function createRetouchActions(deps: RetouchDeps) {
  function errorText(e: unknown): string {
    if (e instanceof HostCallError) return `${deps.translateMessage(e.message)} (${e.code})`;
    if (e instanceof Error) return deps.translateMessage(e.message);
    return String(e);
  }

  function setRetouchActive(active: boolean): void {
    const s = deps.get();
    if (active) {
      if (s.pair || !s.selection || !s.engineSession || s.batchExporting) return;
      deps.clearMaskEditing();
      deps.selectTool();
      deps.set({ retouchActive: true, showingOriginal: false, comparing: false, retouchError: null });
    } else if (s.retouchActive) {
      deps.set({ retouchActive: false, retouchError: null });
    }
  }

  function updateRetouchDraft(patch: Partial<Omit<RetouchDraft, 'strokes'>>): void {
    const s = deps.get();
    deps.set({
      retouchDraft: { ...s.retouchDraft, ...patch },
      retouchError: null,
    });
  }

  function startRetouchDraftStroke(point: [number, number]): void {
    const s = deps.get();
    if (!s.retouchActive || s.retouchBusy || s.pair) return;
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
      deps.set({ retouchError: tz('Paint over an object before applying removal.', '请先在需要消除的物体上涂抹至少一笔。') });
      return;
    }
    const existing = s.sidecar.retouch ?? [];
    const op = createRetouchOp({
      mode: s.retouchDraft.mode,
      feather: s.retouchDraft.feather,
      protectSubject: s.retouchDraft.protectSubject,
      strokes: s.retouchDraft.strokes,
    });

    deps.set({
      retouchBusy: true,
      retouchError: null,
      status: tz('Removing brushed area…', '正在移除涂抹区域…'),
    });
    const session = s.engineSession;
    const selection = s.selection;
    try {
      const api = hostPort();
      if (!api.retouchApply) {
        throw new Error(tz('Engine does not support retouch removal.', '当前引擎不支持涂抹消除。'));
      }
      const [wireOp] = wireRetouchOps([op]);
      await api.retouchApply(session, wireOp!, wireRetouchOps(existing));
      const cur = deps.get();
      if (cur.selection !== selection || cur.engineSession !== session) return;

      deps.pushUndo();
      const nextOps = [...(cur.sidecar.retouch ?? []), op];
      deps.set({
        sidecar: { ...cur.sidecar, retouch: nextOps },
        retouchDraft: { ...cur.retouchDraft, strokes: [] },
        retouchBusy: false,
        retouchError: null,
        status: tz('Object removed non-destructively.', '已完成非破坏性消除。'),
      });
      deps.scheduleSave();
      deps.invalidateView();
      deps.requestPrint();
    } catch (e) {
      if (deps.get().engineSession === session) {
        deps.set({
          retouchBusy: false,
          retouchError: errorText(e),
          status: tz('Retouch failed.', '消除失败。'),
        });
      }
    }
  }

  async function commitOpsList(nextOps: RetouchOp[]): Promise<void> {
    const s = deps.get();
    if (s.retouchBusy || s.pair || !s.selection || !s.engineSession || s.batchExporting) return;
    const session = s.engineSession;
    const selection = s.selection;
    deps.set({ retouchBusy: true, retouchError: null });
    try {
      const api = hostPort();
      await api.retouchSync?.(session, wireRetouchOps(nextOps));
      const cur = deps.get();
      if (cur.selection !== selection || cur.engineSession !== session) return;

      deps.pushUndo();
      deps.set({
        sidecar: {
          ...cur.sidecar,
          ...(nextOps.length ? { retouch: nextOps } : { retouch: undefined }),
        },
        retouchBusy: false,
        retouchError: null,
      });
      deps.scheduleSave();
      deps.invalidateView();
      deps.requestPrint();
    } catch (e) {
      if (deps.get().engineSession === session) {
        deps.set({ retouchBusy: false, retouchError: errorText(e) });
      }
    }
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
    undoRetouchDraftStroke,
    clearRetouchDraft,
    setRetouchHighlight,
    applyRetouchDraft,
    toggleRetouchOp,
    deleteRetouchOp,
    clearAllRetouchOps,
  };
}
