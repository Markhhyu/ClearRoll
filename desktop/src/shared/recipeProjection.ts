// Project the same edit independently onto the two saved views of a photo.
// Preserve raw JSON everywhere except selected fields and their dependencies.
import { CLIPBOARD_GROUPS, GROUP_PATHS, type SettingsClip, applyClip } from './clipboard.ts';
import { canSyncRecipe } from './librarySync.ts';
import { jsonEqual } from './params.ts';
import { syncFieldDetails } from './syncFieldDetails.ts';
import { LINEAR_PROCESS_VERSION, decodeSidecar, encodeSidecar, type Sidecar } from './sidecar.ts';

type Row = Record<string, unknown>;
type Stage = (s: Sidecar) => Sidecar;
const row = (v: unknown): v is Row => !!v && typeof v === 'object' && !Array.isArray(v);
function requireSafe(value: unknown): asserts value {
  if (!value) throw new Error('Cannot project a partial recipe safely');
}

// Project only a known path. Keep its unknown siblings. An opaque parent
// must not silently turn into an empty object.
function read(root: Row, path: string) {
  const [a, b, ...rest] = path.split('.');
  requireSafe(a && rest.length === 0);
  const parent = root[a];
  if (!b) return parent;
  requireSafe(parent === undefined || row(parent));
  return parent?.[b];
}

function assign(dst: Row, path: string, value: unknown) {
  const [a, b] = path.split('.');
  requireSafe(a);
  const original = b ? dst[a] ?? {} : dst;
  requireSafe(row(original));
  // A recipe and a snapshot can share a nested object in memory.
  const parent = b ? { ...original } : dst;
  if (value === undefined) delete parent[b ?? a];
  else parent[b ?? a] = structuredClone(value);
  if (b) {
    if (Object.keys(parent).length) dst[a] = parent;
    else delete dst[a];
  }
}

// A legacy dependency without an enabled look is not enough to activate one.
// Sidecars with payloads or conflicting pins are unsafe to replace.
function checkLook(s: Sidecar) {
  const saved = read(s.raw, 'adjustments.lookLut');
  const dependency = read(s.raw, 'packs.lut');
  if (saved !== undefined) {
    requireSafe(row(saved) && jsonEqual(saved, s.adjustments.lookLut));
    requireSafe(dependency === undefined || jsonEqual(dependency, { id: saved.id, version: saved.version }));
  }
  if (dependency !== undefined) requireSafe(jsonEqual(dependency, s.packs?.lut));
}

function requirePreservedArray(s: Sidecar, path: string) {
  const saved = read(s.raw, path);
  if (saved === undefined) return;
  requireSafe(Array.isArray(saved));
  const encoded = encodeSidecar({ ...s, document: undefined, raw: {} });
  const known = read(encoded, path);
  requireSafe(jsonEqual(saved, JSON.parse(JSON.stringify(known ?? []))));
}

function shape(value: unknown, model: unknown) {
  if (value === undefined) return;
  if (Array.isArray(model)) {
    // Treat unrecognized or truncated arrays as indivisible.
    requireSafe(jsonEqual(value, JSON.parse(JSON.stringify(model))));
  } else if (row(model)) {
    requireSafe(row(value));
    for (const [k, v] of Object.entries(model)) shape(value[k], v);
  } else if (typeof model === 'string' || typeof model === 'number' || typeof model === 'boolean') {
    requireSafe(typeof value === typeof model);
  }
}

function validate(clip: SettingsClip, s: Sidecar, keys: Set<string>) {
  // A confirmed live draft can legitimately differ from the file it
  // started from. Validate the stored shape against its own decoder.
  if (s === clip.settings) s = decodeSidecar(s.raw);
  const model = encodeSidecar({ ...s, document: undefined, raw: {} });
  for (const key of keys) {
    const saved = read(s.raw, key), decoded = read(model, key);
    shape(saved, decoded);
    if (key.startsWith('packs.') && saved !== undefined) requireSafe(jsonEqual(saved, decoded));
    if (key === 'border' && saved !== undefined) requireSafe(typeof saved === 'string' && saved.length > 0);
  }
  if (keys.has('geometry') && s.raw.crop !== undefined) {
    requireSafe(row(s.raw.crop));
    shape(s.raw.crop, read(model, 'geometry.crop'));
  }
  if (keys.has('instant') && s.raw.instant !== undefined) requireSafe(row(s.raw.instant));
  if (keys.has('adjustments.lookLut')) checkLook(s);
  if (clip.groups.includes('localMasks')) requirePreservedArray(s, 'adjustments.local');
  if (clip.groups.includes('printDodgeBurn')) requirePreservedArray(s, 'adjustments.dodgeBurn');
}

function paths(clip: SettingsClip) {
  requireSafe(clip.groups.length && new Set(clip.groups).size === clip.groups.length);
  requireSafe(clip.groups.every(group => CLIPBOARD_GROUPS.includes(group)));
  const keys = new Set<string>();
  for (const group of clip.groups) {
    for (const path of GROUP_PATHS[group]) keys.add(path);
    if (group === 'filmAndPaper') {
      keys.add('packs.film');
      keys.add('packs.print');
      keys.add('curatedLookId');
    }
    if (group === 'framing') keys.add('packs.border');
    if (group === 'postGrade') keys.add('packs.lut');
  }
  return keys;
}

type Observe = (path: string, before: unknown, after: unknown, details: ReturnType<typeof syncFieldDetails>) => void;

function layer(clip: SettingsClip, s: Sidecar, stage: Stage, keys: Set<string>, fresh: boolean,
               observe?: Observe, previewOnly = false): Row | null {
  validate(clip, s, keys);
  const before = encodeSidecar({ ...s, document: undefined, raw: structuredClone(s.raw) });
  const local = applyClip(clip, s);
  const after = clip.groups.includes('filmAndPaper') ? stage(local) : local;
  requireSafe(!incompatible(after));
  // The global switch also controls local edits excluded from this paste.
  if (keys.has('adjustments.enabled') && s.adjustments.enabled !== after.adjustments.enabled) {
    for (const [group, path] of [['localMasks', 'local'], ['printDodgeBurn', 'dodgeBurn']] as const) {
      const unselected = read(s.raw, 'adjustments.' + path);
      if (!clip.groups.includes(group)) requireSafe(!s.adjustments[path]?.length &&
        (unselected === undefined || (Array.isArray(unselected) && !unselected.length)));
    }
  }
  const encoded = encodeSidecar({ ...after, document: undefined, raw: structuredClone(s.raw) });
  const out = { ...s.raw };
  const known = encodeSidecar({ ...s, document: undefined, raw: {} });
  let changed = false;
  for (const path of keys) {
    // Even when a selected value happens to match, check parent integrity.
    read(s.raw, path);
    const old = read(before, path), value = read(encoded, path);
    if (jsonEqual(old, value)) continue;
    // A compound value can itself own future fields. Never truncate them.
    preserveUnknown(read(s.raw, path), read(known, path), value);
    assign(out, path, value);
    observe?.(path, old, value, syncFieldDetails(path, s, after));
    changed = true;
  }
  if (!changed) return null;
  if (fresh) return encodeSidecar({ ...after, state: s.state === 'processed' ? 'stale' : s.state });
  if (keys.has('geometry') && !jsonEqual(before.geometry, encoded.geometry)) {
    // A legacy crop is removed on geometry changes. Keep extensions intact.
    preserveUnknown(s.raw.crop, read(known, 'geometry.crop'), undefined);
    delete out.crop;
  }
  if (!previewOnly && s.state === 'processed') out.state = { stale: {} };
  return out;
}

function preserveUnknown(saved: unknown, known: unknown, next: unknown) {
  if (!row(saved)) return;
  for (const [key, value] of Object.entries(saved)) {
    if (!row(known) || !Object.hasOwn(known, key)) {
      requireSafe(row(next) && Object.hasOwn(next, key) && jsonEqual(value, next[key]));
    } else {
      preserveUnknown(value, known[key], row(next) ? next[key] : undefined);
    }
  }
}

function validSchema(s: Sidecar) {
  const version = s.raw.schemaVersion;
  return version === undefined || (typeof version === 'number' && Number.isInteger(version) && version >= 1);
}

function incompatible(s: Sidecar, pair = false) {
  return s.processVersion === LINEAR_PROCESS_VERSION && (pair || s.params.digitalIntermediate);
}

export function safeSource(s: Sidecar, versions: readonly number[], pair = false): boolean {
  if (!canSyncRecipe(s, versions) || incompatible(s, pair)) return false;
  if (!validSchema(s)) return false;
  if (!s.document) return s.raw.variants === undefined || (Array.isArray(s.raw.variants) && !s.raw.variants.length);
  const id = s.document.activeVariantId;
  const active = s.document.variants.find(v => v.id === id)?.recipe;
  return !!active && validSchema(active) && !incompatible(active, pair) && Array.isArray(s.raw.variants) &&
    s.raw.variants.filter(v => row(v) && v.id === id).length === 1;
}

export function project(
  clip: SettingsClip, target: Sidecar, versions: readonly number[], stage: Stage, fresh = false, pair = false,
): Row | null {
  return projectFields(clip, target, versions, stage, fresh, pair, paths(clip));
}

// A read-only comparison for the two individual style fields. This has no
// storage endpoint and cannot expand a clipboard write or enable a grade.
export function previewStyle(source: Sidecar, target: Sidecar, versions: readonly number[],
  fields: readonly ('curves' | 'hsl')[]) {
  requireSafe(fields.length && fields.every(field => field === 'curves' || field === 'hsl'));
  const clip: SettingsClip = { settings: source, groups: ['postGrade'], sourceName: '' };
  return projectFields(clip, target, versions, s => s, false, false,
    new Set(fields.map(field => 'adjustments.' + field)));
}

// Project only the chosen values, including the absence of a pack pin.
// This comparison cannot invalidate a delivered photo or extend a paste.
export function previewPrintRecipe(source: Sidecar, target: Sidecar, versions: readonly number[]) {
  const clip: SettingsClip = { settings: source, groups: ['filmAndPaper', 'exposure'], sourceName: '' };
  const keys = new Set(['params.filmStock', 'params.printStock', 'params.printBrightnessStops', 'packs.film', 'packs.print']);
  return projectFields(clip, target, versions, s => s, false, false, keys, { previewOnly: true });
}

// Use the same validations and projections as Library sync. Keep only small
// display values. Neither the projected recipe nor a save credential escapes.
export function previewSyncFields(clip: SettingsClip, target: Sidecar, versions: readonly number[], fresh: boolean, pair: boolean) {
  const changes: {
    path: string; active: boolean; before?: string | boolean; after?: string | boolean;
    details?: ReturnType<typeof syncFieldDetails>;
  }[] = [];
  const scalar = (value: unknown) => {
    if (typeof value === 'boolean') return value;
    if (typeof value === 'number' && Number.isFinite(value)) return String(value);
    if (typeof value === 'string' && value.length <= 64 && !/[\\/\r\n]/.test(value)) return value;
    return undefined;
  };
  const collect = (active: boolean): Observe => (path, before, after, details) => {
    changes.push({ path, active, before: scalar(before), after: scalar(after), details });
  };
  projectFields(clip, target, versions, s => s, fresh, pair, paths(clip), { top: collect(false), active: collect(true) });
  return changes;
}

function projectFields(clip: SettingsClip, target: Sidecar, versions: readonly number[], stage: Stage,
  fresh: boolean, pair: boolean, keys: Set<string>,
  options: { top?: Observe; active?: Observe; previewOnly?: boolean } = {}): Row | null {
  requireSafe(safeSource(target, versions, pair));
  requireSafe(safeSource(clip.settings, versions));
  requireSafe(!fresh || (!target.document && Object.keys(target.raw).length === 0));
  validate(clip, clip.settings, keys);
  const doc = target.document;
  const top = layer(clip, target, stage, keys, fresh, options.top, options.previewOnly);
  if (!doc) return top;
  const rows = target.raw.variants;
  requireSafe(!fresh && Array.isArray(rows));
  const id = doc.activeVariantId;
  const indexes = rows.flatMap((r, i) => row(r) && r.id === id ? [i] : []);
  requireSafe(indexes.length === 1);
  const at = indexes[0]!;
  const active = doc.variants.find(v => v.id === id)?.recipe;
  const record: unknown = rows[at];
  requireSafe(active && row(record) && row(record.recipe) && jsonEqual(record.recipe, active.raw));
  if (keys.has('adjustments.lookLut') && clip.settings.processVersion === LINEAR_PROCESS_VERSION &&
      (clip.settings.adjustments.lookLut || target.adjustments.lookLut || active.adjustments.lookLut)) {
    requireSafe((target.processVersion === LINEAR_PROCESS_VERSION) ===
                (active.processVersion === LINEAR_PROCESS_VERSION));
  }
  const inner = layer(clip, active, stage, keys, false, options.active, options.previewOnly);
  if (!top && !inner) return null;
  const out = top ?? { ...target.raw };
  if (!options.previewOnly) out.activeVariantId = id;
  if (inner) {
    const variants = rows.slice();
    variants[at] = { ...record, recipe: inner };
    out.variants = variants;
  }
  return out;
}
