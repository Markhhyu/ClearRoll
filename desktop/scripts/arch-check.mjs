#!/usr/bin/env node
// arch-check.mjs - the desktop app's dependency rules (docs/ARCHITECTURE-RULES.md).
//
// Why a script and not dependency-cruiser: this runs on the TypeScript the app
// already installs, so the gate adds no dependency and no lockfile churn. The
// rules live below; `--strict` turns warnings into errors once the debt list
// (W2/W3) is empty.

import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join, posix, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const desktop = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const srcRoot = join(desktop, 'src');
const strict = process.argv.includes('--strict');

const toPosix = (p) => p.split(sep).join('/');

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, entry.name);
    if (entry.isDirectory()) walk(p, out);
    else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\./.test(entry.name)) out.push(p);
  }
  return out;
}

/** Every module specifier in one file, with its 1-based line. */
function importsOf(file) {
  const text = readFileSync(file, 'utf8');
  const kind = file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, kind);
  const found = [];
  const add = (node, spec) => found.push({ spec, line: sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1 });
  const visit = (node) => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
      if (node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) add(node, node.moduleSpecifier.text);
    } else if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)
        && node.moduleReference.expression && ts.isStringLiteral(node.moduleReference.expression)) {
      add(node, node.moduleReference.expression.text);
    } else if (ts.isImportTypeNode(node) && ts.isLiteralTypeNode(node.argument) && ts.isStringLiteral(node.argument.literal)) {
      add(node, node.argument.literal.text);
    } else if (ts.isCallExpression(node) && node.arguments.length > 0 && ts.isStringLiteralLike(node.arguments[0])) {
      const isRequire = ts.isIdentifier(node.expression) && node.expression.text === 'require';
      const isDynamic = node.expression.kind === ts.SyntaxKind.ImportKeyword;
      if (isRequire || isDynamic) add(node, node.arguments[0].text);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return found;
}

/** A specifier as a src-relative path (relative/alias) or as the package name. */
function resolveSpec(rel, spec) {
  const stripExt = (p) => p.replace(/\.(ts|tsx|js|jsx|json)$/, '');
  if (spec.startsWith('.')) return stripExt(posix.normalize(posix.join(posix.dirname(rel), spec)));
  if (spec.startsWith('@shared/')) return 'src/shared/' + stripExt(spec.slice('@shared/'.length));
  return spec;
}

const RULES = [
  {
    id: 'shared-pure',
    level: 'error',
    why: 'shared/ is the pure layer: no React, no Tauri, no app state. Everything may import it; it imports none of them.',
    from: /^src\/shared\//,
    to: [/^src\/(state|host|canvas|panels|windows|export|platform|i18n)\//, /^(react|react-dom|zustand)(\/|$)/, /^@tauri-apps\//],
  },
  {
    id: 'no-native-code',
    level: 'error',
    why: 'The webview cannot import the Rust shell or the engine; it talks through the host protocol.',
    from: /^src\//,
    to: [/^(src-tauri|engine)(\/|$)/, /^\.\.\/\.\.\/(src-tauri|engine)(\/|$)/],
  },
  {
    id: 'i18n-leaf',
    level: 'error',
    why: 'i18n/ is a leaf: strings must not depend on app state or views.',
    from: /^src\/i18n\//,
    to: [/^src\/(state|host|canvas|panels|windows|export|platform)\//],
  },
  {
    id: 'state-uses-host',
    level: 'warn',
    why: 'Target: state talks to a host port, not the Tauri adapter. Burn down in W2.',
    from: /^src\/state\//,
    to: [/^src\/host\//, /^@tauri-apps\//],
  },
  {
    id: 'state-uses-ui',
    level: 'warn',
    why: 'Target: state has no view dependency (zoom maths belongs in shared/ or domain/). Burn down in W2.',
    from: /^src\/state\//,
    to: [/^src\/canvas\//],
  },
  {
    id: 'library-uses-session',
    level: 'warn',
    why: 'Target: the library does not depend on the editor; opening a collection becomes an app command. Burn down in W2.',
    from: /^src\/state\/library\.ts$/,
    to: [/^src\/state\/session$/],
  },
  {
    id: 'ui-uses-native',
    level: 'error',
    why: 'Views reach the native shell through platform/ and the engine through ports/.',
    from: /^src\/(panels|canvas|windows|export)\//,
    to: [/^src\/host(?:\/|$)/, /^@tauri-apps\//],
  },
  {
    id: 'state-uses-adapter',
    level: 'error',
    why: 'state/ may import ports, never adapters: the composition root (main.tsx) is the only place that picks an implementation.',
    from: /^src\/state\//,
    to: [/^src\/adapters\//],
  },
  {
    id: 'ui-uses-adapter',
    level: 'error',
    why: 'Views go through state/commands and ports; adapters are chosen once, at the composition root.',
    from: /^src\/(panels|canvas|windows|export)\//,
    to: [/^src\/adapters\//],
  },
];

const violations = [];
for (const file of walk(srcRoot)) {
  const rel = toPosix(relative(desktop, file));
  for (const imp of importsOf(file)) {
    const target = resolveSpec(rel, imp.spec);
    for (const rule of RULES) {
      if (!rule.from.test(rel)) continue;
      if (!rule.to.some((re) => re.test(target))) continue;
      violations.push({ rule, rel, line: imp.line, spec: imp.spec, target });
    }
  }
}

const byRule = new Map(RULES.map((r) => [r.id, []]));
for (const v of violations) byRule.get(v.rule.id).push(v);

let errors = 0;
let warnings = 0;
const shown = 8;
for (const rule of RULES) {
  const hits = byRule.get(rule.id);
  if (hits.length === 0) continue;
  if (rule.level === 'error') errors += hits.length; else warnings += hits.length;
  const label = rule.level === 'error' ? 'ERROR' : 'warn ';
  console.log(label + ' ' + rule.id + ' - ' + hits.length + ' import(s)');
  console.log('      ' + rule.why);
  for (const h of hits.slice(0, shown)) console.log('      ' + h.rel + ':' + h.line + '  ' + h.spec);
  if (hits.length > shown) console.log('      ... ' + (hits.length - shown) + ' more');
}

const total = errors + warnings;
if (total === 0) console.log('arch-check: clean (' + walk(srcRoot).length + ' files, ' + RULES.length + ' rules)');
else console.log('arch-check: ' + errors + ' error(s), ' + warnings + ' known debt warning(s)');

if (strict && total > 0) {
  console.log('arch-check: --strict, so known debt fails the gate');
  process.exit(1);
}
process.exit(errors > 0 ? 1 : 0);
