// The review group and its snapshots are ephemeral. They never become an
// export list, a clipboard command or a storage credential.
import { createStore } from 'zustand/vanilla';
import { useStore } from 'zustand';
import { FILMSTRIP_FILTER_DEFAULT, frameMatchesMark, type FilmstripFilter } from '@shared/filmstripFilter';
import type { CatalogEntry } from '@shared/catalog';
import { previewPhotoScope } from '@shared/photoScope';
import { groupReview } from '@shared/groupReview';
import type { Sidecar } from '@shared/sidecar';
import type { DisplayRender } from '@shared/displayImage';
import { preview8, type PreviewPixels } from '../image/colorSpace';
import { libraryMarks } from '../app/libraryActions';

export interface PinnedPhoto {
  path: string;
  image: PreviewPixels;
}

export interface StyleSource extends PinnedPhoto {
  recipe: Sidecar;
  baseline: string;
  draft: boolean;
  /** Read-only observation of this draft's own save, never a write token. */
  draftReceipt?: Readonly<{ stamp?: string }>;
}

interface PhotoFlow {
  filter: FilmstripFilter;
  source: StyleSource | null;
  reference: PinnedPhoto | null;
  comparing: boolean;
  members: readonly string[];
  group: readonly string[];
  roll: readonly string[];
  // The last sync preview is an upper bound, including when empty.
  reviewed: readonly string[] | null;
  // Manual photo checks outlive strip remounts, but never a review group.
  reviewDone: ReadonlySet<string>;
  open: boolean;
}

const initial: PhotoFlow = {
  filter: FILMSTRIP_FILTER_DEFAULT, source: null, reference: null,
  comparing: false, members: [], group: [], roll: [], reviewed: null, reviewDone: new Set(), open: false,
};

export const flowStore = createStore<PhotoFlow>(() => initial);
export const useFlow = <T,>(selector: (s: PhotoFlow) => T) => useStore(flowStore, selector);

export function endPhotoFlow(resetFilter = false) {
  flowStore.setState({ ...initial, filter: resetFilter ? initial.filter : flowStore.getState().filter });
}

export function changeMembers(paths: readonly string[]) {
  const { source, roll, group } = flowStore.getState();
  const members = [...new Set(paths)];
  if (!source) return flowStore.setState({ members });
  const allowed = new Set([...group, ...members]);
  flowStore.setState({ members, group: roll.filter(path => allowed.has(path)) });
}

export function stripReview(current: string | null, visible: readonly string[], flow = flowStore.getState()) {
  if (!flow.source) return null;
  return groupReview({
    group: flow.group, source: flow.source.path, picked: flow.members, current, visible,
  }, flow.reviewDone);
}

export function visibleStrip(frames: readonly { path: string }[], filter = flowStore.getState().filter, entries?: readonly CatalogEntry[]) {
  if (!filter.ratingMin && filter.label === 'all' && filter.flag === 'all') return frames.map(f => f.path);
  const marks = new Map((entries ?? libraryMarks()).map(entry => [entry.path.toLowerCase(), entry]));
  return frames.filter(f => frameMatchesMark(marks.get(f.path.toLowerCase()), filter)).map(f => f.path);
}

/** Existing batch actions operate on the original editor selection.
 * Never reinterpret that selection as the visible review group. */
export function allowEditorBatch(paths: readonly string[], filter = flowStore.getState().filter,
  source = flowStore.getState().source, entries: readonly CatalogEntry[] = libraryMarks()) {
  if (source) return false;
  if (!filter.ratingMin && filter.label === 'all' && filter.flag === 'all') return true;
  return visibleStrip(paths.map(path => ({ path })), filter, entries).length === paths.length;
}

interface Roll {
  frames: readonly { path: string }[];
  selection: string | null;
  picked: string[];
}

export function flowScope(
  roll: Roll,
  gallery?: { current: string | null; visible: readonly string[] },
  state: Pick<PhotoFlow, 'source' | 'members' | 'reviewed' | 'filter' | 'group'> = flowStore.getState(),
  entries?: readonly CatalogEntry[],
) {
  const group = state.source ? state.group : roll.frames.map(f => f.path);
  const strip = visibleStrip(gallery && state.source ? group.map(path => ({ path })) : roll.frames, state.filter, entries);
  const available = new Set(strip);
  const scope = previewPhotoScope({
    group,
    visible: gallery ? gallery.visible.filter(path => available.has(path)) : strip,
    picked: state.source ? state.members : roll.picked,
    source: state.source?.path ?? null,
    current: gallery ? gallery.current : roll.selection,
  });
  const reviewed = state.reviewed && new Set(state.reviewed);
  const targets = reviewed ? scope.syncTargets.filter(p => reviewed.has(p)) : scope.syncTargets;
  return { ...scope, targets };
}

// Capture the committed full-frame render, never a viewport tile, source
// thumbnail or a new host request. render_view already applied geometry.
export function referenceImage(frame: DisplayRender): PreviewPixels {
  const scale = Math.min(1, 800 / Math.max(frame.width, frame.height));
  const w = Math.max(1, Math.round(frame.width * scale));
  const h = Math.max(1, Math.round(frame.height * scale));
  const { data, colorSpace } = preview8(frame, w, h);
  return { width: w, height: h, colorSpace, data: data === frame.data ? data.slice() : data };
}

export function pinPhoto(path: string, frame: DisplayRender, recipe: Sidecar, roll: Roll, source: boolean, baseline: string,
                         draft: boolean, draftReceipt?: StyleSource['draftReceipt']) {
  const photo = { path, image: referenceImage(frame) };
  if (!source) {
    flowStore.setState({ reference: photo });
    return;
  }
  const previous = flowStore.getState();
  const members = previous.source || previous.members.length > 1 ? previous.members : [...roll.picked];
  const order = previous.source ? previous.roll : roll.frames.map(f => f.path);
  const allowed = new Set([...(previous.source ? previous.group : members), path]);
  flowStore.setState({
    source: { ...photo, recipe: structuredClone(recipe), baseline, draft, draftReceipt },
    roll: order,
    group: !previous.source && members.length < 2 ? order : order.filter(p => allowed.has(p)),
    members,
    // Even an explicit repin cannot implicitly add the old source as a
    // target or re-include excluded group members. Refresh is explicit.
    reviewed: previous.reviewed?.filter(p => p !== path) ?? null, open: false,
  });
}
