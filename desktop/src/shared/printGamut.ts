import type { FilmParams } from './params';
import type { DisplaySpace, HelloResult } from './protocol';
import { DEFAULT_PROCESS_VERSION } from './sidecar';

/** Ordinary print views only. PV2 already maps once and explicit proofs own their target.
 * Trials can use a different recipe and even a different host from the editor. */
export function shouldMapPrintGamut(hello: HelloResult | null, display: DisplaySpace | undefined,
                                    processVersion: number, params: FilmParams, pair: boolean, bypass: boolean) {
  return processVersion === DEFAULT_PROCESS_VERSION && display === 'srgb' &&
    !pair && !bypass && !params.digitalIntermediate && !params.scanFilm &&
    !!hello?.view_options?.includes('output_gamut');
}
