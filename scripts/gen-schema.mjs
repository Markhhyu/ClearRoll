#!/usr/bin/env node
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const read = path => readFileSync(resolve(root, path), 'utf8');
const schema = JSON.parse(read('schema/params.schema.json'));
const quote = JSON.stringify;
const entries = Object.entries(schema.parameters);
const formats = schema.outputFormat;
const maskKinds = Object.keys(schema.localMaskKind);
const spaces = schema.targetColorSpace.map(({ value }) => value);
const source = 'schema/params.schema.json';
const banner = `Generated from ${source} by scripts/gen-schema.mjs.`;
const declaration = (name, value) => `export const ${name} = ${JSON.stringify(value, null, 2)} as const;`;
const strings = values => `{${values.map(value => quote(value)).join(', ')}}`;

const nativeField = ([name, field]) => {
  const { wire, path, layer, default: defaultValue, range } = field;
  const value = range ? `double{${defaultValue}}` : quote(defaultValue);
  return [`inline constexpr auto ${name}Default = ${value};`,
    `inline constexpr auto ${name}Layer = ${quote(layer)};`,
    `inline constexpr auto ${name}Wire = ${quote(wire)};`,
    `inline constexpr auto ${name}Path = ${quote(path)};`,
    ...(range ? [`inline constexpr std::array<double, 2> ${name}Range${strings(range)};`] : []),
  ].join('\n');
};

const shared = [`// ${banner}`,
  declaration('PARAMETERS', schema.parameters), declaration('CAMERA_SSF_PROFILES', schema.cameraSsf),
  declaration('SCANNER_MODELS', schema.scannerModel), declaration('LOCAL_MASK_KINDS', maskKinds),
  declaration('OUTPUT_FORMATS', formats), declaration('TARGET_COLOR_SPACES', schema.targetColorSpace.map(({ value, label }) => ({ value, label }))),
  declaration('CLIPBOARD_GROUPS', Object.keys(schema.clipboard)),
  declaration('GROUP_PATHS', Object.fromEntries(Object.entries(schema.clipboard).map(([name, group]) => [name, group.paths]))),
  declaration('DEFAULT_CLIPBOARD_GROUPS', Object.keys(schema.clipboard).filter(name => schema.clipboard[name].default)),
  declaration('LAYER2_DEFAULTS', Object.fromEntries(Object.entries(schema.layer2).map(([key, field]) => [key, field.default]))),
  declaration('LAYER2_RANGES', Object.fromEntries(Object.entries(schema.layer2).filter(([, field]) => field.range)
    .map(([key, field]) => [key, field.range]))),
].join('\n');

const native = [`// ${banner}`, '#pragma once', '', '#include <array>', '#include <string_view>', '',
  'namespace spk::param_schema {', '',
  ...entries.map(nativeField), '',
  ...Object.entries({ cameraSsf: schema.cameraSsf, scannerModel: schema.scannerModel,
    outputFormat: formats }).map(([name, values]) =>
    `inline constexpr std::array<std::string_view, ${values.length}> ${name}${strings(values)};`),
  'struct MaskKind { std::string_view name; int code; };',
  `inline constexpr std::array localMaskKind{${Object.entries(schema.localMaskKind).map(([name, code]) =>
    `MaskKind{${quote(name)}, ${code}}`).join(', ')}};`,
  'struct TargetSpace { std::string_view wire, engine; };',
  `inline constexpr std::array targetColorSpace{${schema.targetColorSpace.map(({ value, engine }) =>
    `TargetSpace{${quote(value)}, ${quote(engine)}}`).join(', ')}};`,
  'inline constexpr std::array targetColorAliases{',
  ...schema.targetColorSpace.flatMap(({ value, engine, aliases }) => [value.toLowerCase(), ...aliases].map(alias =>
    `    TargetSpace{${quote(alias)}, ${quote(engine)}},`)),
  '};', '', 'namespace layer2 {', 'struct Scalar { const char* key; double fallback, minimum, maximum; };',
  ...Object.entries(schema.layer2).map(([key, { default: value, range, hostRange = range }]) => hostRange
    ? `inline constexpr Scalar ${key}{${quote(key)}, ${value}, ${hostRange.join(', ')}};`
    : `inline constexpr bool ${key} = ${value};`),
  '}  // namespace layer2', '', '}  // namespace spk::param_schema',
  ].join('\n');

const agent = [`// ${banner}`,
  "export { LAYER2_RANGES, LOCAL_MASK_KINDS } from '../src/shared/params.generated';",
  declaration('STOCK_CATALOG_FIELDS', Object.fromEntries(entries.filter(([, field]) => field.catalog)
    .map(([name, field]) => [name, field.catalog]))),
].join('\n');

const list = items => items.map(item => `\`${item}\``).join(', ');
const section = [`<!-- ${banner} -->`, '| Capability | Values |', '| --- | --- |',
  `| Export color space | ${list(spaces)} |`, `| Raster export format | ${list(formats)} |`,
  `| Local mask kind | ${list(maskKinds)} |`, `| Camera SSF | ${list(schema.cameraSsf)} |`,
  `| Scanner model | ${list(schema.scannerModel)} |`,
  ...entries.map(([name, { wire, layer, default: value, range, catalog }]) =>
    `| \`${name}\` / \`${wire}\` | ${layer} layer, default \`${value}\`${range ? `, range ${range.join('–')}` : ''}${catalog ? `, IDs from the active ${catalog} catalog` : ''} |`),
].join('\n');

const protocol = 'desktop/HOST-PROTOCOL.md';
const begin = '<!-- BEGIN GENERATED PARAMETER CAPABILITIES -->';
const end = '<!-- END GENERATED PARAMETER CAPABILITIES -->';
const doc = read(protocol).replaceAll('\r\n', '\n');
const from = doc.indexOf(begin);
const to = doc.indexOf(end);
if (from < 0 || to < from) throw new Error(`Missing generated section markers in ${protocol}`);
const outputs = {
  'engine/src/core/params_schema_generated.hpp': `${native}\n`,
  'desktop/src/shared/params.generated.ts': `${shared}\n`,
  'desktop/agent/schema.generated.ts': `${agent}\n`,
  [protocol]: `${doc.slice(0, from + begin.length)}\n${section}\n${doc.slice(to)}`,
};

const check = process.argv.includes('--check');
for (const [path, expected] of Object.entries(outputs)) {
  if (!check) {
    writeFileSync(resolve(root, path), expected);
    continue;
  }
  let actual;
  try { actual = read(path).replaceAll('\r\n', '\n'); }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
  if (actual === expected) continue;
  console.error(`${path} is out of date. Run node scripts/gen-schema.mjs.`);
  process.exitCode = 1;
}
