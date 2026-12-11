import { expect, it, vi } from 'vitest';
import { createMaskActions, MASK_INITIAL } from './masks';

it('switches mask tools without keeping compare active or clearing the wrong mask', () => {
  let state = { ...MASK_INITIAL, showingOriginal: true, comparing: true };
  const choose = vi.fn();
  const actions = createMaskActions({
    get: () => state,
    set: (patch) => { state = { ...state, ...patch }; },
    selectTool: choose,
  });
  actions.editShapeMask('radial');
  expect(state).toEqual({ ...MASK_INITIAL, shapeMaskId: 'radial', selectedMaskId: 'radial', showingOriginal: false, comparing: false });
  actions.editBrushMask('brush');
  actions.editShapeMask(null);
  expect(state).toMatchObject({ shapeMaskId: null, brushMaskId: 'brush' });
  expect(choose).toHaveBeenCalledTimes(2);
  actions.clearMaskEditing();
  expect(state).toMatchObject({ ...MASK_INITIAL, selectedMaskId: 'brush' });
});
