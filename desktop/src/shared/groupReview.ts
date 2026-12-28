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
  const visible = new Set(input.visible);
  for (const path of members) {
    if (completed.has(path)) done.push(path);
    else if (!visible.has(path)) hiddenPending.push(path);
  }

  // Scan the complete filtered strip in its displayed order, including
  // offscreen cells. Wrap once, never jumping back to the open photo.
  const current = input.current && visible.has(input.current) && members.has(input.current) ? input.current : null;
  const outstanding = (path: string) => members.has(path) && !completed.has(path);
  const pending = [...visible].filter(outstanding);
  const cursor = input.current ? input.visible.indexOf(input.current) : -1;
  const next = input.visible.find((path, index) => index > cursor && path !== current && outstanding(path))
    ?? pending.find(path => path !== current) ?? null;

  return { total: members.size, current, done, pending, hiddenPending, next };
}

export type GroupReview = NonNullable<ReturnType<typeof groupReview>>;
