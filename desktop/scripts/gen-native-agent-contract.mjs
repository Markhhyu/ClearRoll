// Snapshot the public, build-time contract shared by the two agent runtimes.
import { build } from 'esbuild';
import { readFile, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const desktop = dirname(dirname(fileURLToPath(import.meta.url)));
const { outputFiles: [bundle] } = await build({
  stdin: {
    contents: [
      "export { photoTools as tools, editPrompt, instructions, promptTemplate } from './agent/tools';",
      "import { document, fields } from './agent/schema';",
      "import { EMPTY_CATALOG } from './src/shared/stocks';",
      "import { newSidecar } from './src/shared/sidecar';",
      "export { LOCAL_MASK_KINDS as maskKinds } from './src/shared/params.generated';",
      "export { LOCAL_GRADE_RANGE, LOCAL_OPTION_RANGE, LOCAL_MAX_LAYERS, DODGE_BURN_EV_RANGE, DODGE_BURN_MAX_LAYERS } from './src/shared/localAdjust';",
      "export { EDGE_FORMATS as edgeFormats, edgeText } from './src/shared/filmEdge';",
      "export { EFFECT_RANGES as effectRanges, edrCalibrationFilm, ownGrain } from './src/shared/params';",
      "export { FILM_FRAMES as filmFrames } from './src/shared/params';",
      "export { WB_KELVIN as whiteBalanceKelvin } from './src/shared/whiteBalance';",
      "export { instantFrameFamily, INSTANT_PAPER_STYLES } from './src/shared/instantFrame';",
      "export { DEFAULT_RECIPES, NAME_TOKENS } from './src/export/recipes';",
      'export const editFields = fields(EMPTY_CATALOG);',
      'export const photoDefaults = document(newSidecar());',
    ].join('\n'),
    resolveDir: desktop,
  },
  bundle: true,
  write: false,
  platform: 'node',
  format: 'esm',
  tsconfig: join(desktop, 'tsconfig.base.json'),
});
const { tools, editPrompt, instructions, promptTemplate, editFields, photoDefaults, maskKinds, edgeFormats, edgeText,
  LOCAL_GRADE_RANGE, LOCAL_OPTION_RANGE, LOCAL_MAX_LAYERS, DODGE_BURN_EV_RANGE, DODGE_BURN_MAX_LAYERS,
  effectRanges, edrCalibrationFilm, ownGrain, filmFrames, whiteBalanceKelvin, DEFAULT_RECIPES, NAME_TOKENS,
  instantFrameFamily, INSTANT_PAPER_STYLES } = await import(
  'data:text/javascript;base64,' + Buffer.from(bundle.contents).toString('base64')
);
const rows = (values) => '[\n' + values.map((value) => '    ' + JSON.stringify(value)).join(',\n') + '\n  ]';
const { stocks } = JSON.parse(await readFile(
  join(desktop, '../assets/FilmStocks/StockCatalog.json'), 'utf8',
));
const forStocks = (calculate, keep) => Object.fromEntries(stocks
  .map((stock) => [stock.id, calculate(stock)]).filter(([, value]) => keep(value)));
const edrCalibration = forStocks((stock) => edrCalibrationFilm(stock.id), Boolean);
const stockGrain = forStocks((stock) => ownGrain(stock.id), (value) => value !== 1);
const edgeLabels = forStocks(
  (stock) => ['135', '120_645'].map((format) => edgeText({ ...stock, name: 'FALLBACK' }, format)),
  ([label]) => label !== 'FALLBACK',
);
const contract = ['{',
  '  "tools": ' + rows(tools) + ',',
  '  "prompt": ' + JSON.stringify(editPrompt) + ',',
  '  "instructions": ' + JSON.stringify(instructions) + ',',
  '  "promptTemplate": ' + JSON.stringify(promptTemplate) + ',',
  '  "fields": ' + rows(editFields) + ',',
  '  "photoDefaults": ' + JSON.stringify(photoDefaults) + ',',
  '  "maskKinds": ' + JSON.stringify(maskKinds) + ',',
  '  "maskLimits": ' + JSON.stringify({
    grade: Object.entries(LOCAL_GRADE_RANGE), optional: Object.entries(LOCAL_OPTION_RANGE),
    localLayers: LOCAL_MAX_LAYERS, opticalLayers: DODGE_BURN_MAX_LAYERS, opticalEv: DODGE_BURN_EV_RANGE,
  }) + ',',
  '  "edgeFormats": ' + rows(edgeFormats) + ',',
  '  "edgeLabels": ' + JSON.stringify(edgeLabels) + ',',
  '  "effectRanges": ' + JSON.stringify(effectRanges) + ',',
  '  "edrCalibration": ' + JSON.stringify(edrCalibration) + ',',
  '  "stockGrain": ' + JSON.stringify(stockGrain) + ',',
  '  "filmFrames": ' + rows(filmFrames) + ',',
  '  "whiteBalanceKelvin": ' + JSON.stringify(whiteBalanceKelvin) + ',',
  '  "defaultRecipes": ' + rows(DEFAULT_RECIPES) + ',',
  '  "nameTokens": ' + JSON.stringify(NAME_TOKENS) + ',',
  '  "instantFrameFamilies": ' + JSON.stringify(forStocks((s) => instantFrameFamily(s.id), Boolean)) + ',',
  '  "instantPapers": ' + JSON.stringify(INSTANT_PAPER_STYLES.filter((s) => !s.auto).map((s) => s.id)),
  '}',
  '',
].join('\n');
const target = join(desktop, 'agent/native-contract.json');
if (process.argv.includes('--check')) {
  const committed = await readFile(target, 'utf8');
  if (committed.replaceAll('\r\n', '\n') !== contract) {
    throw new Error('Stale agent/native-contract.json. Run node scripts/gen-native-agent-contract.mjs from desktop.');
  }
} else {
  await writeFile(target, contract);
}
