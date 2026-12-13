// recipes.ts — an export recipe (`Export/ExportRecipe.swift`): format, depth,
// colour space, size, naming, folder and what to do about an existing file.
// Pure; `recipes.test.ts` pins the naming.

import { TARGET_COLOR_SPACES } from '@shared/params.generated';
import { jsonEqual } from '@shared/params';
import type { OutputFormat, TargetColorSpace } from '@shared/protocol';

export type ExportFormat = 'jpeg' | 'png' | 'tiff' | 'di' | 'webp' | 'avif' | 'jxl' | 'exr';
export type ExportSpace = TargetColorSpace;
export const EXPORT_SPACES = TARGET_COLOR_SPACES.map(({ value, label }) => ({ value, label }));
export type NameToken = 'originalName' | 'filmStock' | 'printStock' | 'date';
export const NAME_TOKENS: NameToken[] = ['originalName', 'filmStock', 'printStock', 'date'];
export type ExistingPolicy = 'addSuffix' | 'overwrite' | 'skip';

export type WatermarkPosition = 'bottom-right' | 'bottom-left' | 'top-right' | 'top-left' | 'center';
export type WatermarkFont = 'sans' | 'hand' | 'cjk';
export interface WatermarkSettings {
  /** Native built-in font only. Absent means sans. */
  font?: WatermarkFont;
  text: string;
  position: WatermarkPosition;
  /** 0.05..1 */
  opacity: number;
  /** fraction of the short edge, 0.01..0.20 */
  size: number;
}

export interface ExportRecipe {
  id: string;
  name: string;
  format: ExportFormat;
  bitDepth: 8 | 12 | 16 | 32;
  colorSpace: ExportSpace;
  quality: number;
  /** Absent in older recipes: uncompressed and no extra preview page. */
  tiffCompression?: 'none' | 'lzw' | 'deflate';
  embedsPreview?: boolean;
  /** 0 = the frame's own size. */
  longEdge: number;
  /** Draw the instant-print card when the film is a Polaroid/Instax stock. */
  instantFrame?: boolean;
  folder: { kind: 'besideOriginal' } | { kind: 'fixed'; path: string };
  subfolder: string;
  existing: ExistingPolicy;
  watermark?: WatermarkSettings;
  naming: { order: NameToken[]; tokens: NameToken[]; separator: string };
}

const naming = (): ExportRecipe['naming'] => ({ order: [...NAME_TOKENS], tokens: ['originalName', 'filmStock', 'printStock'], separator: '_' });

export const DEFAULT_RECIPES: ExportRecipe[] = [
  { id: 'jpeg-p3', name: 'JPEG — Display P3', format: 'jpeg', bitDepth: 8, colorSpace: 'display-p3', quality: 92, longEdge: 0, instantFrame: true, folder: { kind: 'besideOriginal' }, subfolder: 'ClearRoll', existing: 'addSuffix', naming: naming() },
  { id: 'tiff-prophoto', name: 'TIFF 16-bit — ProPhoto', format: 'tiff', bitDepth: 16, colorSpace: 'prophoto', quality: 100, longEdge: 0, instantFrame: true, folder: { kind: 'besideOriginal' }, subfolder: 'ClearRoll', existing: 'addSuffix', naming: naming() },
  { id: 'png-srgb', name: 'PNG 8-bit — sRGB', format: 'png', bitDepth: 8, colorSpace: 'sRGB', quality: 100, longEdge: 0, instantFrame: true, folder: { kind: 'besideOriginal' }, subfolder: 'ClearRoll', existing: 'addSuffix', naming: naming() },
  { id: 'di', name: 'HDR — Cineon DI (wide latitude)', format: 'di', bitDepth: 16, colorSpace: 'display-p3', quality: 100, longEdge: 0, instantFrame: false, folder: { kind: 'besideOriginal' }, subfolder: '_prints', existing: 'addSuffix', naming: naming() },
];

export const extensionOf = (r: ExportRecipe) => (r.format === 'jpeg' ? 'jpg' : r.format === 'tiff' || r.format === 'di' ? 'tif' : r.format);

/** The host's `format` for a recipe. The legacy `png` name still means 8 bit. */
export function hostFormat(r: ExportRecipe): OutputFormat {
  if (r.format === 'jpeg' || r.format === 'webp' || r.format === 'avif' || r.format === 'jxl' || r.format === 'exr') return r.format;
  if (r.format === 'png') return r.bitDepth === 16 ? 'png16' : 'png';
  return r.bitDepth === 8 ? 'tiff8' : 'tiff16';
}

export interface NameContext {
  originalName: string;
  filmStock: string;
  printStock: string;
  date: Date;
}

const pad = (n: number) => String(n).padStart(2, '0');

/** The filename stem; every token empty falls back to the original name. */
export function stem(r: ExportRecipe, c: NameContext): string {
  const chosen = r.naming.order.filter((t) => r.naming.tokens.includes(t));
  const parts = chosen
    .map((t) => {
      switch (t) {
        case 'originalName':
          return c.originalName;
        case 'filmStock':
          return c.filmStock;
        case 'printStock':
          return c.printStock;
        case 'date':
          return `${c.date.getFullYear()}-${pad(c.date.getMonth() + 1)}-${pad(c.date.getDate())}`;
      }
    })
    .filter((s) => s.length > 0);
  const joined = parts.join(r.naming.separator);
  return (joined || c.originalName).replace(/[/\\:]/g, '-');
}

/** A stock's name as it goes into a file name: spaces to underscores, no maker prefix doubled. */
export const stockToken = (name: string) => name.replace(/^(Kodak|Fujifilm|Fuji)\s+(Professional\s+)?/, '').replace(/\s+/g, '_');

/** The next free name under the policy: `x.jpg`, `x-2.jpg`, `x-3.jpg`… */
export async function resolveTarget(
  dir: string,
  base: string,
  ext: string,
  policy: ExistingPolicy,
  exists: (p: string) => Promise<boolean>,
  join: (d: string, n: string) => string,
): Promise<{ path: string; overwrite: boolean } | null> {
  const first = join(dir, `${base}.${ext}`);
  if (!(await exists(first))) return { path: first, overwrite: false };
  if (policy === 'overwrite') return { path: first, overwrite: true };
  if (policy === 'skip') return null;
  for (let i = 2; i < 10000; i++) {
    const p = join(dir, `${base}-${i}.${ext}`);
    if (!(await exists(p))) return { path: p, overwrite: false };
  }
  return null;
}

export function decodeRecipes(raw: unknown): ExportRecipe[] {
  if (!Array.isArray(raw)) return DEFAULT_RECIPES;
  const out: ExportRecipe[] = [];
  for (const r of raw) {
    if (!r || typeof r !== 'object') continue;
    const o = r as Partial<ExportRecipe>;
    const base = DEFAULT_RECIPES.find((d) => d.format === o.format) ?? DEFAULT_RECIPES[0]!;
    const n = o.naming;
    out.push({
      ...base,
      ...o,
      ...(o.format === 'webp' ? { bitDepth: 8 } as const : {}),
      ...(o.format === 'avif' ? { bitDepth: 12 } as const : {}),
      ...(o.format === 'jxl' ? { bitDepth: 16 } as const : {}),
      ...(o.format === 'exr' ? { bitDepth: 32 } as const : {}),
      id: typeof o.id === 'string' ? o.id : `r${out.length}`,
      ...(o.tiffCompression !== undefined ? { tiffCompression: o.tiffCompression === 'lzw' || o.tiffCompression === 'deflate' ? o.tiffCompression : 'none' } : {}),
      ...(o.embedsPreview !== undefined ? { embedsPreview: o.embedsPreview === true } : {}),
      ...(o.instantFrame !== undefined ? { instantFrame: o.instantFrame === true } : {}),
      naming: {
        order: Array.isArray(n?.order) ? [...n.order.filter((t) => NAME_TOKENS.includes(t)), ...NAME_TOKENS.filter((t) => !n.order.includes(t))] : [...NAME_TOKENS],
        tokens: (() => {
          const on = Array.isArray(n?.tokens) ? n.tokens.filter((t) => NAME_TOKENS.includes(t)) : [];
          return on.length ? on : (['originalName'] as NameToken[]);
        })(),
        separator: typeof n?.separator === 'string' ? n.separator : '_',
      },
    } as ExportRecipe);
  }
  // Older versions silently saved edits over a built-in ID. Preserve those
  // edits as custom while restoring the preset that the ID/name promises.
  const recovered: ExportRecipe[] = [];
  for (let i = 0; i < out.length; i++) {
    const r = out[i]!;
    const builtin = DEFAULT_RECIPES.find((d) => d.id === r.id);
    if (builtin && !jsonEqual(r, builtin)) {
      recovered.push({ ...r, id: `custom-recovered-${i}`, name: `${r.name} (custom)` });
      out[i] = structuredClone(builtin);
    }
  }
  return out.length ? [...out, ...recovered] : DEFAULT_RECIPES;
}

function settings({ id: _id, name: _name, tiffCompression = 'none', embedsPreview = false, ...rest }: ExportRecipe) {
  return { ...rest, tiffCompression, embedsPreview };
}

// Match both the generated ID and the unchanged automatic name. Explicit
// copies and renamed recipes can intentionally have the same settings.
function automaticSource(r: ExportRecipe) {
  if (!/^(?:custom-recovered-\d+|(?:custom|draft)-[a-f\d-]{36})$/i.test(r.id)) return;
  if (r.id.startsWith('custom-recovered-') && r.name === 'Digital Intermediate (custom)') return 'di';
  return DEFAULT_RECIPES.find((d) => r.name === `${d.name} (custom)`)?.id;
}

export function workingCopySource(r: ExportRecipe) {
  return r.id.startsWith('draft-') ? automaticSource(r) : undefined;
}

function equivalentCopy(r: ExportRecipe, recipes: ExportRecipe[]) {
  const source = automaticSource(r);
  if (!source) return;
  const value = settings(r);
  return recipes.find((other) => other.id !== r.id && (other.id === source || automaticSource(other) === source)
    && jsonEqual(value, settings(other)));
}

/** Fold legacy copies in the picker only. Opening Export never rewrites the file. */
export function recipeList(recipes: ExportRecipe[], lastUsed: unknown) {
  const builtins = recipes.filter((r) => DEFAULT_RECIPES.some((d) => d.id === r.id));
  const visible: ExportRecipe[] = [];
  let last = lastUsed;
  for (const recipe of recipes) {
    const match = equivalentCopy(recipe, builtins) ?? equivalentCopy(recipe, visible);
    if (!match) visible.push(recipe);
    else if (last === recipe.id) last = match.id;
  }
  return { recipes: visible, last };
}

export function editRecipe(recipes: ExportRecipe[], current: number, patch: Partial<ExportRecipe>) {
  const index = Math.min(current, recipes.length - 1);
  const r = recipes[index]!;
  const next = { ...r, ...patch };
  if (next.name === r.name && jsonEqual(settings(next), settings(r))) return { recipes, current: index };

  const builtin = DEFAULT_RECIPES.some((d) => d.id === r.id);
  if (builtin) {
    next.name = patch.name ?? `${r.name} (custom)`;
    next.id = `draft-${crypto.randomUUID()}`;
  }
  const match = equivalentCopy(next, recipes);
  if (match) {
    const kept = builtin ? recipes : recipes.filter((_, i) => i !== index);
    return { recipes: kept, current: kept.indexOf(match) };
  }
  // Only reuse our own working copy. Renaming it or making an explicit copy
  // preserves a separate preset, as do older copies with distinct settings.
  const target = builtin
    ? recipes.findIndex((item) => workingCopySource(item) === r.id)
    : index;
  if (target < 0 || (builtin && patch.name !== undefined)) {
    return { recipes: [...recipes, next], current: recipes.length };
  }
  return { recipes: recipes.map((item, i) => i === target ? { ...next, id: item.id } : item), current: target };
}

export function recipeSummary(r: ExportRecipe): string {
  if (r.format === 'di') return 'HDR — Cineon Digital Intermediate (wide latitude)';
  const space = EXPORT_SPACES.find((space) => space.value === r.colorSpace)?.label ?? r.colorSpace;
  return `${r.format.toUpperCase()} · ${r.bitDepth} bit · ${space}`;
}
