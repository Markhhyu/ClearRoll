// Editing one local mask leaves compare/original view and deactivates the
// other mask tool. Actual mask adjustments stay in the adjustment slice.
//
// WP-3E adds a second kind of mask layer: a print-side optical dodge/burn layer
// (`adjustments.dodgeBurn`). The canvas drives both through the same handles and
// the same O overlay, so the helpers below are the one place that knows which
// list a layer id lives in — an overlay must never copy a dodge/burn layer into
// `adjustments.local` (different stage, different host key, different pixels).

import { withDodgeBurn, type Adjustments } from '@shared/adjustments';
import type { DodgeBurnLayer, LocalAdjustment, LocalMaskKind } from '@shared/localAdjust';

/** The `hello.view_options` entry a host advertises when it prints dodge/burn. */
export const OPTICAL_DODGE_BURN_CAPABILITY = 'optical_dodge_burn';

export interface MaskState {
  shapeMaskId: string | null;
  brushMaskId?: string | null;
  selectedMaskId: string | null;
  maskOverlay: boolean;
  maskOverlayMode: 'red' | 'alpha';
  /** The next print-side dodge/burn stroke erases instead of painting. A dodge
   *  layer carries no `brushErase` field (each stroke carries its own `erase`),
   *  so the mode is a session preference rather than a layer setting. */
  dodgeBrushErase: boolean;
}

export const MASK_INITIAL: MaskState = {
  shapeMaskId: null, brushMaskId: null, selectedMaskId: null, maskOverlay: false, maskOverlayMode: 'red',
  dodgeBrushErase: false,
};

/** Which list a mask layer lives in. */
export type MaskTarget = 'local' | 'dodgeBurn';
/** A local grade or a print-side dodge/burn layer — the canvas handles both. */
export type MaskLayer = LocalAdjustment | DodgeBurnLayer;
/** A brush overlay also reads the brush tool settings only a local layer stores. */
export type MaskBrushLayer = MaskLayer & { brushRadius?: number; brushFeather?: number; brushErase?: boolean };
/** The fields a canvas handle or a brush stroke may commit. */
export type MaskShapePatch = Partial<
  Pick<MaskLayer, 'x0' | 'y0' | 'x1' | 'y1' | 'cx' | 'cy' | 'radius' | 'radiusY' | 'angle' | 'feather' | 'strokes'>
>;

/** Every mask layer of a document: local grades first, then dodge/burn. */
export function maskLayers(a: Adjustments): MaskLayer[] {
  return [...(a.local ?? []), ...(a.dodgeBurn ?? [])];
}

/** Does this document contain a mask the O overlay could draw at all? */
export function hasDrawableMask(a: Adjustments): boolean {
  return (a.local?.length ?? 0) > 0 || (a.dodgeBurn?.length ?? 0) > 0;
}

/** Which list a layer id lives in; an unknown id reads as a local grade. */
export function maskTargetOf(a: Adjustments, id: string): MaskTarget {
  return (a.dodgeBurn ?? []).some((layer) => layer.id === id) ? 'dodgeBurn' : 'local';
}

/**
 * Write one mask layer's shape into the list it actually lives in. Every canvas
 * handle and every brush stroke commits through here, so a dodge/burn layer can
 * never leak into `adjustments.local`. A functional patch reads the layer as it
 * is in the store right now, which is what an appended stroke needs.
 */
export function patchMaskLayer(
  a: Adjustments,
  target: MaskTarget,
  id: string,
  patch: MaskShapePatch | ((layer: MaskLayer) => MaskShapePatch),
): Adjustments {
  // The patch only carries shape fields, which both layer kinds have, so the
  // layer keeps its own kind of record (a local grade stays a local grade).
  const apply = <T extends MaskLayer>(layer: T): T => ({
    ...layer,
    ...(typeof patch === 'function' ? patch(layer) : patch),
  }) as T;
  if (target === 'dodgeBurn') {
    return withDodgeBurn(a, (a.dodgeBurn ?? []).map((layer) => (layer.id === id ? apply(layer) : layer)));
  }
  return { ...a, local: (a.local ?? []).map((layer) => (layer.id === id ? apply(layer) : layer)) };
}

/**
 * Whether a print-side dodge/burn layer may be drawn on the canvas at all.
 * PV1 never reaches the paper stage and a host without the capability cannot
 * print one, so in both cases the handles and the O overlay stay away — the
 * layer is kept in the sidecar, but nothing pretends to edit pixels here.
 */
export function dodgeBurnCanvasVisible(input: {
  processVersion: number;
  viewOptions: readonly string[] | undefined;
  noFilm: boolean;
}): boolean {
  return input.processVersion >= 2 && !input.noFilm
    && (input.viewOptions?.includes(OPTICAL_DODGE_BURN_CAPABILITY) ?? false);
}

export interface CanvasMaskIds {
  shapeMaskId: string | null;
  brushMaskId: string | null;
  selectedMaskId: string | null;
}

export interface CanvasMasks {
  shapeMask: MaskLayer | null;
  shapeTarget: MaskTarget;
  brushMask: MaskBrushLayer | null;
  brushTarget: MaskTarget;
  /** The layer the O overlay draws; null means draw nothing and request nothing. */
  overlayMask: MaskLayer | null;
}

/**
 * Which mask layers the canvas shows. Local grades keep their exact old
 * behaviour (the selected layer wins, otherwise the first local mask). A
 * dodge/burn layer is reachable only while {@link dodgeBurnCanvasVisible}, and
 * when it is not, the overlay draws nothing instead of falling back to a local
 * mask the user did not select.
 */
export function resolveCanvasMasks(
  a: Adjustments,
  ids: CanvasMaskIds,
  options: { dodgeBurnVisible: boolean },
): CanvasMasks {
  const local = a.local ?? [];
  const dodge = options.dodgeBurnVisible ? (a.dodgeBurn ?? []) : [];
  const find = (id: string | null, kinds: readonly LocalMaskKind[]) => {
    if (!id) return null;
    const layer = [...local, ...dodge].find((candidate) => candidate.id === id && kinds.includes(candidate.kind));
    return layer ? { layer, target: maskTargetOf(a, layer.id) } : null;
  };
  const shape = find(ids.shapeMaskId, ['radial', 'linear']);
  const brush = find(ids.brushMaskId, ['brush', 'subject']);
  const selected = ids.selectedMaskId ? maskLayers(a).find((layer) => layer.id === ids.selectedMaskId) : undefined;
  const selectedIsHiddenDodge = !!selected && maskTargetOf(a, selected.id) === 'dodgeBurn' && !options.dodgeBurnVisible;
  return {
    shapeMask: shape?.layer ?? null,
    shapeTarget: shape?.target ?? 'local',
    brushMask: brush?.layer ?? null,
    brushTarget: brush?.target ?? 'local',
    overlayMask: selectedIsHiddenDodge ? null : (selected ?? local[0] ?? null),
  };
}

interface MaskDeps {
  get(): MaskState;
  set(patch: Partial<MaskState> & { showingOriginal?: boolean; comparing?: boolean }): void;
  selectTool(): void;
}

export function createMaskActions({ get, set, selectTool }: MaskDeps) {
  function edit(kind: 'shapeMaskId' | 'brushMaskId', id: string | null) {
    if (id) {
      selectTool();
      set({ shapeMaskId: null, brushMaskId: null, [kind]: id, selectedMaskId: id, showingOriginal: false, comparing: false });
    } else if (get()[kind]) {
      set({ [kind]: null });
    }
  }
  function clearMaskEditing() {
    if (get().shapeMaskId) set({ shapeMaskId: null });
    if (get().brushMaskId) set({ brushMaskId: null });
  }
  return {
    editShapeMask: (id: string | null) => edit('shapeMaskId', id),
    editBrushMask: (id: string | null) => edit('brushMaskId', id),
    clearMaskEditing,
    /** Add/Subtract for the next dodge/burn brush stroke (a panel preference). */
    setDodgeBrushErase: (on: boolean) => {
      if (get().dodgeBrushErase !== on) set({ dodgeBrushErase: on });
    },
  };
}
