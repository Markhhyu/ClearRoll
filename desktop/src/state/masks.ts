// Editing one local mask leaves compare/original view and deactivates the
// other mask tool. Actual mask adjustments stay in the adjustment slice.
export interface MaskState {
  radialMaskId: string | null;
  brushMaskId?: string | null;
}

export const MASK_INITIAL: MaskState = { radialMaskId: null, brushMaskId: null };

interface MaskDeps {
  get(): MaskState;
  set(patch: Partial<MaskState> & { showingOriginal?: boolean; comparing?: boolean }): void;
  selectTool(): void;
}

export function createMaskActions({ get, set, selectTool }: MaskDeps) {
  function edit(kind: keyof MaskState, id: string | null) {
    if (id) {
      selectTool();
      set({ ...MASK_INITIAL, [kind]: id, showingOriginal: false, comparing: false });
    } else if (get()[kind]) {
      set({ [kind]: null });
    }
  }
  function clearMaskEditing() {
    if (get().radialMaskId) set({ radialMaskId: null });
    if (get().brushMaskId) set({ brushMaskId: null });
  }
  return {
    editRadialMask: (id: string | null) => edit('radialMaskId', id),
    editBrushMask: (id: string | null) => edit('brushMaskId', id),
    clearMaskEditing,
  };
}
