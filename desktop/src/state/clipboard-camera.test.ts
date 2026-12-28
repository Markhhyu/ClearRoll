import { expect, it, vi } from 'vitest';
import { DEFAULT_CLIPBOARD_GROUPS, type ClipboardGroup } from '@shared/clipboard';
import { resolveFilmEdgeParams } from '@shared/filmEdge';
import { decodeSidecar, encodeSidecar, newSidecar, type Sidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';
import { createClipboardActions } from './clipboard';

const catalog = new StockCatalog(stockData.stocks);

async function paste(raw: unknown, groups: ClipboardGroup[]) {
  const source = newSidecar();
  source.adjustments = { ...source.adjustments, exposure: 0.75 };
  let state = {
    selection: 'target.CR2', picked: ['target.CR2'], sidecar: decodeSidecar(raw),
    clipboard: { groups, settings: source, sourceName: 'source' }, clipboardGroups: groups,
    catalog, pair: null, batchExporting: false, stalePacks: [], status: '',
  };
  const pushUndo = vi.fn();
  const save = vi.fn(() => encodeSidecar(state.sidecar));
  const actions = createClipboardActions({
    get: () => state,
    set: (patch) => { state = { ...state, ...patch }; },
    newEditorSidecar: newSidecar, filmStageSidecar: (s: Sidecar) => s,
    processVersions: () => [1, 2], pushUndo, resetUndoCoalescing: vi.fn(),
    scheduleSave: save, requestPrint: vi.fn(), scheduleRedecode: vi.fn(),
  });
  await actions.pasteSettings();
  return { pushUndo, save, sidecar: state.sidecar };
}

it('pastes into a reopened 4:3 photo without assigning a date back camera', async () => {
  const target = newSidecar();
  target.params = resolveFilmEdgeParams({ ...target.params, filmFormatMM: 32 }, target.geometry,
    null, catalog, { width: 4000, height: 3000 });
  const raw = encodeSidecar(target);
  expect(raw).toMatchObject({ params: { dateBack: { active: false, camera: null } } });
  for (const groups of [DEFAULT_CLIPBOARD_GROUPS, ['postGrade']] as const) {
    const { pushUndo, save } = await paste(structuredClone(raw), [...groups]);
    expect(pushUndo).toHaveBeenCalledOnce();
    expect(save).toHaveBeenCalledOnce();
    expect(save.mock.results[0]?.value).toMatchObject({
      adjustments: { exposure: 0.75 }, params: { dateBack: { camera: null } },
    });
  }
});

it('still refuses a live paste that would replace a malformed camera', async () => {
  const raw = { params: { dateBack: { camera: 42 } }, adjustments: { exposure: -1 } };
  const { pushUndo, save, sidecar } = await paste(structuredClone(raw), ['postGrade']);
  expect(sidecar.raw).toEqual(raw);
  expect(sidecar.adjustments.exposure).toBe(-1);
  expect(pushUndo).not.toHaveBeenCalled();
  expect(save).not.toHaveBeenCalled();
});
