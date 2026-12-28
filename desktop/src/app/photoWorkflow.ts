import { libraryStore, visibleEntries } from '../state/library';
import { sessionStore } from '../state/session';
import { flowScope, flowStore, stripReview, visibleStrip } from '../state/photoFlow';

/** Shared by the gallery and editor. A restored filter cannot silently
 * add a target to an already reviewed list. No paths here authorize edits. */
export function reviewScope() {
  const gallery = libraryStore.getState();
  const current = gallery.anchor && gallery.selection.includes(gallery.anchor)
    ? gallery.anchor : gallery.selection.at(-1) ?? null;
  return flowScope(sessionStore.getState(), gallery.open
    ? { current, visible: visibleEntries().map(entry => entry.path) } : undefined);
}

export function readPhotoFlow() {
  const state = flowStore.getState(), scope = reviewScope();
  const editor = sessionStore.getState();
  return {
    current: scope.current,
    source: scope.source,
    reference: state.reference?.path ?? scope.source,
    follows: !state.reference,
    comparing: state.comparing,
    visible: scope.visible,
    picked: state.source ? state.members : sessionStore.getState().picked,
    hidden: scope.hiddenPicks,
    targets: scope.targets,
    preview: state.reviewed ? scope.targets : null,
    stripReview: state.source ? stripReview(editor.selection,
      visibleStrip(editor.frames, state.filter, libraryStore.getState().catalog.entries), state) : null,
  };
}

export function openStyleReview() {
  const scope = reviewScope();
  if (!scope.syncTargets.length || sessionStore.getState().batchExporting) return;
  flowStore.setState({ reviewed: scope.targets, open: true });
}
