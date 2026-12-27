// Research copy only. An offline edit has two possible destination records in one file.
import { GROUP_PATHS, type SettingsClip, applyClip } from '@shared/clipboard';
import { canSyncRecipe } from '@shared/librarySync';
import { jsonEqual } from '@shared/params';
import { LINEAR_PROCESS_VERSION, encodeSidecar, type Sidecar } from '@shared/sidecar';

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
  const parent = b ? dst[a] ?? {} : dst;
  requireSafe(row(parent));
  if (value === undefined) delete parent[b ?? a];
  else parent[b ?? a] = structuredClone(value);
  if (b) {
    if (Object.keys(parent).length) dst[a] = parent;
    else delete dst[a];
  }
}

// A legacy dependency without an enabled look is not enough to activate one.
// Sidecars with payloads or conflicting pins are outside the experiment.
function checkLook(s: Sidecar) {
  const saved = read(s.raw, 'adjustments.lookLut');
  const dependency = read(s.raw, 'packs.lut');
  if (saved !== undefined) {
    requireSafe(row(saved) && jsonEqual(saved, s.adjustments.lookLut));
    requireSafe(jsonEqual(dependency, { id: saved.id, version: saved.version }));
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
  if (clip.groups.includes('postGrade')) checkLook(s);
  if (clip.groups.includes('localMasks')) requirePreservedArray(s, 'adjustments.local');
  if (clip.groups.includes('printDodgeBurn')) requirePreservedArray(s, 'adjustments.dodgeBurn');
}

function paths(clip: SettingsClip) {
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

function layer(clip: SettingsClip, s: Sidecar, stage: Stage, keys: Set<string>, fresh: boolean): Row | null {
  validate(clip, s, keys);
  const version = s.raw.schemaVersion;
  requireSafe(version === undefined || (typeof version === 'number' && Number.isInteger(version) && version >= 1));
  const before = encodeSidecar({ ...s, document: undefined, raw: structuredClone(s.raw) });
  const local = applyClip(clip, s);
  const after = stage(local);
  const encoded = encodeSidecar({ ...after, document: undefined, raw: structuredClone(s.raw) });
  const out = structuredClone(s.raw);
  let changed = false;
  for (const path of keys) {
    // Even when a selected value happens to match, check parent integrity.
    read(s.raw, path);
    const old = read(before, path), value = read(encoded, path);
    if (jsonEqual(old, value)) continue;
    assign(out, path, value);
    changed = true;
  }
  if (!changed) return null;
  if (fresh) return encodeSidecar({ ...after, state: s.state === 'processed' ? 'stale' : s.state });
  if (keys.has('geometry') && !jsonEqual(before.geometry, encoded.geometry)) delete out.crop;
  if (s.state === 'processed') out.state = { stale: {} };
  return out;
}

export function project(
  clip: SettingsClip, target: Sidecar, versions: readonly number[], stage: Stage, fresh = false,
): Row | null {
  requireSafe(canSyncRecipe(target, versions));
  requireSafe(!fresh || (!target.document && Object.keys(target.raw).length === 0));
  const keys = paths(clip);
  validate(clip, clip.settings, keys);
  const doc = target.document;
  const top = layer(clip, target, stage, keys, fresh);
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
  if (clip.groups.includes('postGrade') && clip.settings.processVersion === LINEAR_PROCESS_VERSION &&
      (clip.settings.adjustments.lookLut || target.adjustments.lookLut || active.adjustments.lookLut)) {
    requireSafe((target.processVersion === LINEAR_PROCESS_VERSION) ===
                (active.processVersion === LINEAR_PROCESS_VERSION));
  }
  const inner = layer(clip, active, stage, keys, false);
  if (!top && !inner) return null;
  const out = top ?? { ...target.raw };
  out.activeVariantId = id;
  if (inner) {
    const variants = rows.slice();
    variants[at] = { ...record, recipe: inner };
    out.variants = variants;
  }
  return out;
}
