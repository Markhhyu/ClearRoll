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
  actions.editRadialMask('radial');
  expect(state).toEqual({ radialMaskId: 'radial', brushMaskId: null, showingOriginal: false, comparing: false });
  actions.editBrushMask('brush');
  actions.editRadialMask(null);
  expect(state).toMatchObject({ radialMaskId: null, brushMaskId: 'brush' });
  expect(choose).toHaveBeenCalledTimes(2);
  actions.clearMaskEditing();
  expect(state).toMatchObject(MASK_INITIAL);
});
