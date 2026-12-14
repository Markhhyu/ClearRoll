import { pickedFilmParams } from './params';
import { BUILTIN_FILM_PRESETS, patchFromBuiltinPreset, type BuiltinPreset } from './presets';
import { LINEAR_PROCESS_VERSION, newSidecar, type Sidecar } from './sidecar';
import type { StockCatalog } from './stocks';

// Never infer a look from slider values: an ordinary hand edit can match one.
export function hasCuratedLook(sc: Sidecar): boolean {
  return !!sc.curatedLookId && BUILTIN_FILM_PRESETS.some(
    p => p.id === sc.curatedLookId && p.params.filmStock === sc.params.filmStock,
  );
}

/** Built-ins are complete recipes based on the defaults. Only the framing
 * and local layers travel across this boundary, never the previous grade. */
export function cleanFilmRecipe(sc: Sidecar, preset?: BuiltinPreset): Sidecar {
  const { params, adjustments } = preset ? patchFromBuiltinPreset(preset) : structuredClone(newSidecar());
  const { filmEdge, dateBack, overscanCarrier } = sc.params;
  const { local, dodgeBurn, lookLut } = sc.adjustments;
  const packs = { ...sc.packs };
  delete packs.preset;
  // A PV1 file can carry a dormant PV2 look. Leave it alone.
  if (sc.processVersion === LINEAR_PROCESS_VERSION) delete packs.lut;
  else if (lookLut) adjustments.lookLut = lookLut;
  return {
    ...sc, curatedLookId: preset?.id, noFilm: false, placementNeedsFit: false,
    params: { ...params, filmEdge, dateBack, overscanCarrier },
    adjustments: { ...adjustments, local, dodgeBurn },
    packs: Object.keys(packs).length ? packs : undefined,
  };
}

/** Film trials and committing their selection must start from the same recipe. */
export function stockRecipe(sc: Sidecar, stock: string, catalog: StockCatalog, keepPaper = false): Sidecar {
  const leaving = hasCuratedLook(sc);
  const base = leaving ? cleanFilmRecipe(sc) : sc;
  const params = pickedFilmParams(base.params, stock, catalog, keepPaper && !leaving);
  const next = { ...base, params, noFilm: false };
  delete next.curatedLookId;
  return next;
}
