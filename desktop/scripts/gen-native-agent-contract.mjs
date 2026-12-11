// Snapshot the public, build-time contract shared by the two agent runtimes.
import { build } from 'esbuild';
import { writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const desktop = dirname(dirname(fileURLToPath(import.meta.url)));
const { outputFiles: [bundle] } = await build({
  stdin: {
    contents: [
      "export { tools, editPrompt, instructions } from './agent/tools';",
      "import { document, fields } from './agent/schema';",
      "import { EMPTY_CATALOG } from './src/shared/stocks';",
      "import { newSidecar } from './src/shared/sidecar';",
      "export { LOCAL_MASK_KINDS as maskKinds } from './src/shared/params.generated';",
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
const { tools, editPrompt, instructions, editFields, photoDefaults, maskKinds, DEFAULT_RECIPES, NAME_TOKENS } = await import(
  'data:text/javascript;base64,' + Buffer.from(bundle.contents).toString('base64')
);
const rows = (values) => '[\n' + values.map((value) => '    ' + JSON.stringify(value)).join(',\n') + '\n  ]';
const contract = ['{',
  '  "tools": ' + rows(tools) + ',',
  '  "prompt": ' + JSON.stringify(editPrompt) + ',',
  '  "instructions": ' + JSON.stringify(instructions) + ',',
  '  "fields": ' + rows(editFields) + ',',
  '  "photoDefaults": ' + JSON.stringify(photoDefaults) + ',',
  '  "maskKinds": ' + JSON.stringify(maskKinds) + ',',
  '  "defaultRecipes": ' + rows(DEFAULT_RECIPES) + ',',
  '  "nameTokens": ' + JSON.stringify(NAME_TOKENS),
  '}',
  '',
].join('\n');
await writeFile(join(desktop, 'agent/native-contract.json'), contract);
