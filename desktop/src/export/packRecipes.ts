import type { PackPreset } from '../ports/packs';
import { DEFAULT_RECIPES, EXPORT_SPACES, NAME_TOKENS, type ExportRecipe, type NameToken, type WatermarkSettings } from './recipes';

const object = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null;
const within = (value: unknown, min: number, max: number): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value >= min && value <= max;
const tokens = (input: unknown): NameToken[] => Array.isArray(input)
  ? [...new Set(input.filter((token): token is NameToken => NAME_TOKENS.includes(token as NameToken)))] : [];
const safeFileText = (value: string): boolean => !/[<>:"/\\|?*]/.test(value) && [...value].every((char) => char.charCodeAt(0) >= 32);
const POSITION = ['bottom-right', 'bottom-left', 'top-right', 'top-left', 'center'] as const;

function watermark(value: unknown): WatermarkSettings | null {
  const w = object(value);
  if (!w || typeof w.text !== 'string' || !w.text.trim() || new TextEncoder().encode(w.text).length > 200) return null;
  const position = POSITION.find((item) => item === w.position);
  if (!position || !within(w.opacity, 0.05, 1) || !within(w.size, 0.01, 0.2)) return null;
  const font = w.font;
  if (font !== undefined && font !== 'sans' && font !== 'hand' && font !== 'cjk') return null;
  return { text: w.text, position, opacity: w.opacity, size: w.size, ...(font ? { font } : {}) };
}

export function packedWatermark(entry: PackPreset): WatermarkSettings | null {
  return watermark(entry.payload);
}

/** A pack contributes settings, never its own recipe ID or a destination path. */
export function packedExportRecipe(entry: PackPreset): Omit<ExportRecipe, 'id'> | null {
  const payload = object(entry.payload);
  if (payload?.schemaVersion !== 1 || payload.kind !== 'export') return null;
  const r = object(payload.recipe);
  const defaults = DEFAULT_RECIPES.find((d) => d.format === r?.format);
  if (!r || !defaults) return null;
  const { id: _id, ...base } = defaults;
  const name = (typeof payload.name === 'string' ? payload.name.trim() : '') || entry.pack.name || entry.pack.id;
  const colorSpace = EXPORT_SPACES.find((option) => option.value === r.colorSpace)?.value ?? base.colorSpace;
  const subfolder = typeof r.subfolder === 'string' && r.subfolder.length <= 120 && safeFileText(r.subfolder)
    && !/[. ]$/.test(r.subfolder) && !/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(r.subfolder)
    ? r.subfolder : base.subfolder;
  const naming = object(r.naming);
  const order = tokens(naming?.order);
  const chosen = tokens(naming?.tokens);
  const separator = typeof naming?.separator === 'string' && naming.separator.length <= 12
    && safeFileText(naming.separator) ? naming.separator : base.naming.separator;
  return {
    ...base, name, colorSpace, subfolder,
    bitDepth: base.format === 'tiff' && (r.bitDepth === 8 || r.bitDepth === 16) ? r.bitDepth : base.bitDepth,
    quality: within(r.quality, 1, 100) ? r.quality : base.quality,
    longEdge: within(r.longEdge, 0, 16384) && Number.isInteger(r.longEdge) ? r.longEdge : base.longEdge,
    tiffCompression: r.tiffCompression === 'lzw' || r.tiffCompression === 'deflate' ? r.tiffCompression : 'none',
    embedsPreview: r.embedsPreview === true,
    instantFrame: typeof r.instantFrame === 'boolean' ? r.instantFrame : base.instantFrame,
    // The user can deliberately enable overwrite on the local copy.
    existing: r.existing === 'skip' ? 'skip' : 'addSuffix',
    watermark: watermark(r.watermark) ?? undefined,
    naming: { order: [...order, ...NAME_TOKENS.filter((token) => !order.includes(token))],
      tokens: chosen.length ? chosen : [...base.naming.tokens], separator },
  };
}
