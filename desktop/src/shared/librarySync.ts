// Library sync edits saved JSON directly. Unselected fields (especially local
// masks) may contain data the running editor doesn't know how to round-trip.
import { applyClip, DEFAULT_CLIPBOARD_GROUPS, GROUP_PATHS, type SettingsClip } from './clipboard.ts';
import { canSaveSidecar, encodeSidecar, LINEAR_PROCESS_VERSION, type Sidecar } from './sidecar.ts';

type Row = Record<string, unknown>;
const isRow = (v: unknown): v is Row => !!v && typeof v === 'object' && !Array.isArray(v);

export function canSyncRecipe(photo: Sidecar, versions: readonly number[]): boolean {
  if (!canSaveSidecar(photo, versions)) return false;
  const doc = photo.document;
  if (!doc) return photo.raw.activeVariantId == null;
  // Do not redirect a batch write to the first variant if the saved id
  // names a recipe this desktop could not decode.
  if (photo.raw.activeVariantId != null && photo.raw.activeVariantId !== doc.activeVariantId) return false;
  const active = doc.variants.find((v) => v.id === doc.activeVariantId);
  return !!active && canSaveSidecar(active.recipe, versions);
}

function updateRecipe(raw: Row, encoded: Row, syncLook: boolean): Row {
  const fields: Row = { ...raw, state: encoded.state };
  for (const section of ['params', 'decode', 'adjustments', 'packs']) {
    const old = raw[section];
    const values = encoded[section];
    const updated = isRow(old) ? { ...old } : {};
    for (const key of syncFields[section] ?? []) {
      if (!syncLook && (key === 'lookLut' || key === 'lut')) continue;
      if (isRow(values) && values[key] !== undefined) updated[key] = values[key];
      else delete updated[key];
    }
    if (Object.keys(updated).length) fields[section] = updated;
    else delete fields[section];
  }
  if (encoded.placementNeedsFit) fields.placementNeedsFit = true;
  else delete fields.placementNeedsFit;
  return fields;
}

// The default groups consist of direct recipe fields and fields one level
// down. Stock and LUT pins accompany the settings that select them.
const syncFields: Record<string, string[]> = { packs: ['film', 'print', 'lut'] };
for (const group of DEFAULT_CLIPBOARD_GROUPS) {
  for (const path of GROUP_PATHS[group]) {
    const [section, key] = path.split('.');
    if (section && key) (syncFields[section] ??= []).push(key);
  }
}

export function encodeLibrarySync(clip: SettingsClip, target: Sidecar): Row {
  const next = applyClip(clip, target);
  // Avoid serializing inactive variants or snapshots, including unknown rows.
  const encoded = encodeSidecar({ ...next, document: undefined, state: next.state === 'processed' ? 'stale' : next.state });
  if (Object.keys(target.raw).length === 0) return encoded;
  const syncLook = clip.settings.processVersion === LINEAR_PROCESS_VERSION && target.processVersion === LINEAR_PROCESS_VERSION;
  const out = updateRecipe(target.raw, encoded, syncLook);
  const rows = target.raw.variants;
  if (!target.document || !Array.isArray(rows)) return out;

  // decodeSidecar uses the first well-formed occurrence of each id. Keep
  // malformed rows and duplicate ids in their original positions.
  const id = target.document.activeVariantId;
  const index = rows.findIndex((row) => isRow(row) && row.id === id && isRow(row.recipe));
  if (index >= 0) {
    const row = rows[index];
    const variants = rows.slice();
    variants[index] = { ...row, recipe: updateRecipe(row.recipe, encoded, syncLook) };
    out.variants = variants;
    out.activeVariantId = id;
  }
  return out;
}
