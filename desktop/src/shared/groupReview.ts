import { previewPhotoScope, type PhotoScopeInput } from './photoScope';

/** A manual review checklist for the editor. The pinned photo belongs to
 * the checklist even when unchecked. No sync targets or write permissions
 * are derived from this list. */
export function groupReview(input: PhotoScopeInput, completed: ReadonlySet<string>) {
  const scope = previewPhotoScope(input);
  if (!scope.source) return null;

  const members = new Set([scope.source, ...scope.gridMarks, ...scope.hiddenPicks]);
  const done: string[] = [], hiddenPending: string[] = [];
  // Keep the actual strip as our cursor space. An unselected photo can be
  // open between two members without having ever belonged to this group.
  const visible = new Set(scope.visible);
  const completedKeys = new Set([...completed].map(path => path.toLowerCase()));
  const isDone = (path: string) => completedKeys.has(path.toLowerCase());
  for (const path of members) {
    if (isDone(path)) done.push(path);
    else if (!visible.has(path)) hiddenPending.push(path);
  }

  // Count and return only canonical, unambiguous group entries, but keep
  // the cursor in the actual strip (including outsiders). The first
  // occurrence owns a position when the strip repeats a path alias.
  const positions = new Map<string, number>();
  input.visible.forEach((path, index) => {
    const key = path.toLowerCase();
    if (!positions.has(key)) positions.set(key, index);
  });
  const current = scope.current && members.has(scope.current) ? scope.current : null;
  const pending = scope.visible.filter(path => members.has(path) && !isDone(path));
  const cursor = input.current ? positions.get(input.current.toLowerCase()) ?? -1 : -1;
  const next = pending.find(path => path !== current && positions.get(path.toLowerCase())! > cursor)
    ?? pending.find(path => path !== current) ?? null;

  return { total: members.size, current, done, pending, hiddenPending, next };
}

export type GroupReview = NonNullable<ReturnType<typeof groupReview>>;
