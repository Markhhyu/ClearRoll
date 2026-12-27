// Automatic open-time repairs (such as seeding a film edge) must not
// replace unedited layer arrays with the editor's tolerant, lossy decode.
import { decodeDodgeBurn, decodeLocalAdjustments } from '@shared/localAdjust';
import { LOCAL_MASK_KINDS } from '@shared/params.generated';
import { jsonEqual } from '@shared/params';
import { encodeSidecar as encodeRecipe, isFutureSchemaSidecar, type Sidecar } from '@shared/sidecar';

type Row = Record<string, unknown>;
const record = (value: unknown): value is Row => !!value && typeof value === 'object' && !Array.isArray(value);

function layers(raw: Row, key: 'local' | 'dodgeBurn') {
  const value = record(raw.adjustments) ? raw.adjustments[key] : undefined;
  return Array.isArray(value) ? value : [];
}

// Only the editor's persistence path uses this wrapper. Batch compatibility
// checks still compare the original arrays with the unmodified serializer.
export function encodeSidecar(sidecar: Sidecar): Row {
  const out = encodeRecipe(sidecar);
  if (isFutureSchemaSidecar(sidecar)) return out;
  const doc = sidecar.document;
  const active = doc?.variants.find(v => v.id === doc.activeVariantId);
  const row = active && Array.isArray(out.variants) ? out.variants.find((item, index) =>
    record(item) && item.id === active.id && !doc?.unknownVariants?.some(v => v.index === index)) : undefined;
  for (const key of ['local', 'dodgeBurn'] as const) {
    const raw = layers(sidecar.raw, key);
    const current = sidecar.adjustments[key] ?? [];
    const same = jsonEqual(raw, current);
    if (!same) {
      // Legacy rows with no id get a fresh one on each decode. Match
      // generated ids by decoded position, skipping opaque rows.
      let index = 0;
      const stable = raw.map(item => {
        if (!record(item) || !LOCAL_MASK_KINDS.some(kind => kind === item.kind)) return item;
        const id = current[index++]?.id;
        if (!id || (typeof item.id === 'string' && item.id)) return item;
        const generated = key === 'local' ? /^local-\d+$/ : /^dodge-\d+$/;
        return generated.test(id) ? { ...item, id } : item;
      });
      const decoded = key === 'local' ? decodeLocalAdjustments(stable) : decodeDodgeBurn(stable);
      if (!jsonEqual(decoded, current)) continue; // This list was explicitly edited or cleared.
      if (raw.length && record(out.adjustments)) {
        out.adjustments = { ...out.adjustments, [key]: structuredClone(raw) };
      }
    }
    // A loaded document can have its own (even empty or absent) array on
    // the active row. After switching recipes or restoring a snapshot, the
    // new recipe owns both views, even if the target row came from disk.
    if (active && record(row) && record(row.recipe) && record(row.recipe.adjustments)) {
      const original = active.fromDisk && Array.isArray(sidecar.raw.variants)
        ? active.recipe.raw.adjustments : out.adjustments;
      const next = { ...row.recipe.adjustments };
      if (record(original) && Object.hasOwn(original, key)) next[key] = structuredClone(original[key]);
      else delete next[key];
      row.recipe.adjustments = next;
    }
  }
  return out;
}
