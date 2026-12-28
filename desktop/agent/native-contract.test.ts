import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { DEFAULT_RECIPES, NAME_TOKENS } from '../src/export/recipes';
import { EDGE_FORMATS, edgeText } from '../src/shared/filmEdge';
import { INSTANT_PAPER_STYLES, instantFrameFamily } from '../src/shared/instantFrame';
import { EFFECT_RANGES, FILM_FRAMES, edrCalibrationFilm, ownGrain } from '../src/shared/params';
import { WB_KELVIN } from '../src/shared/whiteBalance';
import { EMPTY_CATALOG, type Stock } from '../src/shared/stocks';
import { newSidecar } from '../src/shared/sidecar';
import { LOCAL_MASK_KINDS } from '../src/shared/params.generated';
import { DODGE_BURN_EV_RANGE, DODGE_BURN_MAX_LAYERS, LOCAL_GRADE_RANGE, LOCAL_MAX_LAYERS, LOCAL_OPTION_RANGE } from '../src/shared/localAdjust';
import { document, fields } from './schema';
import { editPrompt, instructions, photoTools, promptTemplate } from './tools';

describe('native agent contract', () => {
  it('matches the existing CLI and MCP contract', () => {
    const file = new URL('./native-contract.json', import.meta.url);
    const catalog = new URL('../../assets/FilmStocks/StockCatalog.json', import.meta.url);
    const { stocks } = JSON.parse(readFileSync(catalog, 'utf8')) as { stocks: Stock[] };
    expect(JSON.parse(readFileSync(file, 'utf8'))).toEqual({
      tools: photoTools,
      prompt: editPrompt,
      instructions,
      promptTemplate,
      fields: fields(EMPTY_CATALOG),
      photoDefaults: document(newSidecar()),
      maskKinds: LOCAL_MASK_KINDS,
      maskLimits: {
        grade: Object.entries(LOCAL_GRADE_RANGE),
        optional: Object.entries(LOCAL_OPTION_RANGE),
        localLayers: LOCAL_MAX_LAYERS,
        opticalLayers: DODGE_BURN_MAX_LAYERS,
        opticalEv: DODGE_BURN_EV_RANGE,
      },
      edgeFormats: EDGE_FORMATS,
      edgeLabels: Object.fromEntries(stocks.map((stock) => [stock.id, ['135', '120_645']
        .map((format) => edgeText({ ...stock, name: 'FALLBACK' }, format))] as const)
        .filter(([, [label]]) => label !== 'FALLBACK')),
      effectRanges: EFFECT_RANGES,
      edrCalibration: Object.fromEntries(stocks.map(({ id }) => [id, edrCalibrationFilm(id)]).filter(([, val]) => val)),
      stockGrain: Object.fromEntries(stocks.map(({ id }) => [id, ownGrain(id)]).filter(([, val]) => val !== 1)),
      filmFrames: FILM_FRAMES,
      whiteBalanceKelvin: WB_KELVIN,
      defaultRecipes: DEFAULT_RECIPES,
      nameTokens: NAME_TOKENS,
      instantFrameFamilies: Object.fromEntries(stocks.map(({ id }) => [id, instantFrameFamily(id)]).filter(([, val]) => val)),
      instantPapers: INSTANT_PAPER_STYLES.filter((style) => !style.auto).map((style) => style.id),
    });
  });
});
