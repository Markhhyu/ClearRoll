// Library sync edits saved JSON directly. Unselected fields (especially local
// masks) may contain data the running editor doesn't know how to round-trip.
import { canSaveSidecar, type Sidecar } from './sidecar.ts';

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
