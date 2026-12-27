/** A read-only selection preview. Paths alone cannot authorize a sync or a save. */
export interface PhotoScopeInput {
  /** Ordered photos in the editing group, before filtering. */
  readonly group: readonly string[];
  /** Complete filtered order, not just the cells mounted in the viewport. */
  readonly visible: readonly string[];
  readonly picked: readonly string[];
  /** The explicitly focused photo, independent of the range anchor and picks. */
  readonly current: string | null;
  /** The pinned style source, independent of focus and comparison reference. */
  readonly source: string | null;
}

// Match catalog path identity, keeping the spelling of the group entry.
// Ambiguous entries in a non-catalog roll cannot identify a single photo.
function groupPaths(group: readonly string[]) {
  const paths = new Map<string, string | null>();
  for (const path of group) {
    if (!path) continue;
    const key = path.toLowerCase();
    if (!paths.has(key)) paths.set(key, path);
    else if (paths.get(key) !== path) paths.set(key, null);
  }
  return paths;
}

export function previewPhotoScope(input: PhotoScopeInput) {
  const group = groupPaths(input.group);
  const resolve = (path: string | null) => path ? group.get(path.toLowerCase()) ?? null : null;
  const shown = new Set<string>();
  for (const path of input.visible) {
    const entry = resolve(path);
    if (entry) shown.add(entry);
  }
  const picked = new Set(input.picked.map(resolve));
  const current = resolve(input.current);
  const source = resolve(input.source);
  const focus = current && shown.has(current) ? current : null;
  const visible = Object.freeze([...shown]);
  const gridMarks = visible.filter(path => picked.has(path));
  const hiddenPicks: string[] = [];
  const syncTargets: string[] = [];

  // A filter or a view sort must not reorder the editing group. A hidden
  // source stays pinned, but a hidden pick never joins this preview.
  for (const path of group.values()) {
    if (!path || !picked.has(path)) continue;
    if (!shown.has(path)) hiddenPicks.push(path);
    else if (source && path !== source) syncTargets.push(path);
  }

  return Object.freeze({
    current: focus,
    visible,
    singleMarks: Object.freeze(focus ? [focus] : []),
    gridMarks: Object.freeze(gridMarks),
    hiddenPicks: Object.freeze(hiddenPicks),
    source,
    syncTargets: Object.freeze(syncTargets),
  });
}

/** Keep rapid steps relative to the pending frame. Never fall back to a
 * different photo when a filter removes the navigation target. */
export function adjacentPhoto(
  scope: ReturnType<typeof previewPhotoScope>,
  direction: -1 | 1,
  pending: string | null = null,
): string | null {
  const target = pending ?? scope.current;
  if (!target) return null;
  const key = target.toLowerCase();
  const index = scope.visible.findIndex(path => path.toLowerCase() === key);
  return index < 0 ? null : scope.visible[index + direction] ?? null;
}
