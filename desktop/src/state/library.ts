import { inspectOutputs, verifyMedia } from './projectContent';
import { readEditSnapshot, readPreviewSnapshot, withEditReceipt } from './editSnapshot';
import { pathKey, sameReceipt, type ContentStatus, type OutputRef } from '@shared/outputIdentity';
// library.ts — the persistent catalog behind the Library view.
//
// v1 keeps this deliberately small: the catalog is one JSON store entry
// (`Catalog/catalog.json`), previews are cached JPEGs the Rust side keeps in
// `Catalog/thumbs`, and every entry refers to the original file by absolute
// path. The originals are never copied, moved or modified.

import { createStore } from 'zustand/vanilla';
import { useStore } from 'zustand';
import {
  type Catalog,
  type CatalogEntry,
  type ColorLabel,
  type Flag,
  type LibraryFilters,
  type Rating,
  type SortSetting,
  FILTERS_DEFAULT,
  SORT_DEFAULT,
  addImportedFiles,
  createCollection,
  createSmartCollection,
  deleteCollection,
  deleteSmartCollection,
  emptyCatalog,
  filterEntries,
  folderContains,
  folderKey,
  libraryPhotos,
  positiveNumber,
  removeEntries,
  renameEntry,
  renameCollection,
  renameSmartCollection,
  setCollectionMembership,
  sortEntries,
  sourceEntries,
  updateEntries,
} from '@shared/catalog';
import { availableMedia, CHANNELS, readDrafts, type Channel, type PostDraft, type PostDrafts } from '@shared/publication';
import { linkShot, markPublication, recordOutputs, type CreativeProject, type FinishedPhoto, type ProjectTarget } from '@shared/creativeProject';
import { type FileEntry, baseName, joinPath, platform } from '../platform';
import { hostPort } from '../ports/host';
import { poolPort } from '../ports/pool';
import { catalogPort, type CatalogQuery } from '../ports/catalog';
import type { DisplayImage } from '@shared/displayImage';
import type { ProbeResult } from '@shared/protocol';
import { openCollectionFromLibrary } from '../app/openCollection';
import { flowStore } from './photoFlow';
import { registerLibraryActions } from '../app/libraryActions';
import { currentSelection, editorOwns, hasOpenDraft, saveOffline } from '../app/selection';
import { thumbs } from './thumbs';
import { updateSamples, type SampleChange } from '@shared/samples';
import { settingsStore } from './settings';
import { matchesImportFormat, type ImportFormat } from '@shared/fileTypes';
import { isRawPath } from '@shared/whiteBalance';
import { decodeXmp, encodeXmp } from '@shared/xmp';
import { DEFAULT_CLIPBOARD_GROUPS, type SettingsClip } from '@shared/clipboard';
import { project, safeSource } from '@shared/recipeProjection';
import { checkMaterials } from './recipeMaterials';
import { isPairPath } from '@shared/pair';
import { jsonEqual } from '@shared/params';
import { decodeSidecar, legacyProcessVersions, newSidecar, type Sidecar } from '@shared/sidecar';
import { t } from '../i18n';

/** Long edge of the preview thumbnails the grid shows. */
const THUMB_EDGE = 512;
/** How many thumbnails are pulled from the host at once. */
const THUMB_CONCURRENCY = 3;
const THUMB_MEMORY_LIMIT = 192;
/** Folder imports at least this big use the render pool for previews. */
const IMPORT_POOL_MIN = 8;

export interface LibraryState {
  catalog: Catalog;
  /** Ref equality distinguishes the saved snapshot from optimistic edits. */
  persistedCatalog: Catalog | null;
  browseResult: { catalog: Catalog; filters: LibraryFilters; paths: Set<string> } | null;
  /** Entry path → data URL of the cached preview. */
  thumbs: Record<string, string>;
  filters: LibraryFilters;
  sort: SortSetting;
  /** Selected entry paths, in click order. */
  selection: string[];
  /** Shift keeps its origin, while the last click always owns focus. */
  rangeOrigin?: string | null;
  anchor: string | null;
  /** Pinned comparison reference for this app session. */
  referencePath: string | null;
  /** Non-null while an import runs; the value is a human-readable status. */
  busy: string | null;
  progress: { done: number; total: number } | null;
  ready: boolean;
  /** The Library overlay replaces the editor until the user opens a photo. */
  open: boolean;
  importOpen: boolean;
  /** A one-shot error for the UI to surface. */
  error: string | null;
  /** Imported paths whose camera preview could not be read; retryable. */
  failures: string[];
}

const initial = (): LibraryState => ({
  catalog: emptyCatalog(),
  persistedCatalog: null,
  browseResult: null,
  thumbs: {},
  filters: FILTERS_DEFAULT,
  sort: SORT_DEFAULT,
  selection: [],
  anchor: null,
  referencePath: null,
  busy: null,
  progress: null,
  ready: false,
  open: false,
  importOpen: false,
  error: null,
  failures: [],
});

export const libraryStore = createStore<LibraryState>(() => initial());

// The filmstrip reuses the catalogue previews currently resident in the UI.
thumbs.setFallback((path) => libraryStore.getState().thumbs[path] ?? null);

export function useLibrary<T>(selector: (s: LibraryState) => T): T {
  return useStore(libraryStore, selector);
}

function set(patch: Partial<LibraryState>) {
  libraryStore.setState(patch.selection ? { rangeOrigin: null, ...patch } : patch);
}

function store() {
  return libraryStore.getState();
}

/** Persist the catalog; failures are surfaced but never fatal. */
let saveQueue: Promise<void> = Promise.resolve();

function saveError(catalog: Catalog, error: unknown) {
  const message = String(error);
  const { persistedCatalog } = store();
  // A rejected optimistic write never reached disk. Allow the clean baseline
  // to reload after the form closes. The form itself retains unsaved text.
  const stale = message.includes('Agent changed the library') && store().catalog === catalog && !!persistedCatalog;
  if (stale) set({ catalog: persistedCatalog, browseResult: null });
  set({ error: `Could not save the catalog: ${message}` });
  return stale;
}

function persist() {
  const catalog = store().catalog;
  // Keep this write's receipt separate from later saves and the library's shared error.
  const result = saveQueue
    .then(async () => {
      await catalogPort().save(catalog);
      set({ persistedCatalog: catalog });
      return 'saved' as const;
    })
    .catch((e: unknown) => {
      return saveError(catalog, e) ? 'stale' as const : 'unconfirmed' as const;
    });
  saveQueue = result.then(() => {});
  return result;
}

function persistEntries(paths: readonly string[]) {
  if (paths.length === 0) return Promise.resolve();
  const catalog = store().catalog;
  const wanted = new Set(paths);
  const entries = catalog.entries.filter((entry) => wanted.has(entry.path));
  if (entries.length === 0) return Promise.resolve();
  saveQueue = saveQueue
    .then(async () => {
      const port = catalogPort();
      if (port.supportsNativeQuery?.() && port.upsertEntries) {
        try {
          await port.upsertEntries(entries, catalog.updatedAt || Date.now(), catalog.agentRevision ?? 0);
          set({ persistedCatalog: catalog });
          return;
        } catch {
          // An older shell or non-incremental mock falls back to full document save.
        }
      }
      await port.save(catalog);
      set({ persistedCatalog: catalog });
    })
    .catch((e: unknown) => { saveError(catalog, e); });
  return saveQueue;
}

function persistDeletedEntries(paths: readonly string[]) {
  if (paths.length === 0) return Promise.resolve();
  const catalog = store().catalog;
  saveQueue = saveQueue
    .then(async () => {
      const port = catalogPort();
      if (port.supportsNativeQuery?.() && port.deleteEntries) {
        try {
          await port.deleteEntries(paths, catalog.updatedAt || Date.now(), catalog.agentRevision ?? 0);
          set({ persistedCatalog: catalog });
          return;
        } catch {
          // An older shell or non-incremental mock falls back to full document save.
        }
      }
      await port.save(catalog);
      set({ persistedCatalog: catalog });
    })
    .catch((e: unknown) => { saveError(catalog, e); });
  return saveQueue;
}

function bytesToDataUrl(bytes: Uint8Array, mime = 'image/jpeg'): string {
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return `data:${mime};base64,${btoa(binary)}`;
}

function base64ToDataUrl(base64: string): string {
  return `data:image/jpeg;base64,${base64}`;
}

/** Encode the RGBA preview to a JPEG so the thumb store stays small. */
async function toJpeg(image: { width: number; height: number; data: Uint8Array }): Promise<Uint8Array | null> {
  const canvas = document.createElement('canvas');
  canvas.width = image.width;
  canvas.height = image.height;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  const pixels = new Uint8ClampedArray(image.data.length);
  pixels.set(image.data);
  ctx.putImageData(new ImageData(pixels, image.width, image.height), 0, 0);
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.86));
  if (!blob) return null;
  return new Uint8Array(await blob.arrayBuffer());
}

/** Read the embedded preview for RAW or a resized image for raster files. */
async function readThumb(entry: CatalogEntry, worker: number | null = null): Promise<string | null> {
  const embeddedOnly = isRawPath(entry.path);
  // A pool worker answers `thumbnail` without owning a session.
  const preview: DisplayImage = worker !== null
    ? await poolPort().thumbnail(worker, entry.path, THUMB_EDGE, embeddedOnly)
    : await hostPort().thumbnail(entry.path, THUMB_EDGE, embeddedOnly);
  const jpeg = await toJpeg(preview);
  if (!jpeg) return null;
  await catalogPort().thumbSave(entry.path, jpeg).catch(() => '');
  return bytesToDataUrl(jpeg);
}

type IndexedMetadata = Pick<CatalogEntry, 'capturedAt' | 'shooting'>;

/** The host can probe metadata even when the embedded preview is missing. */
async function readShootingMetadata(worker: number | null, path: string): Promise<IndexedMetadata | null> {
  try {
    const reply: ProbeResult = worker !== null
      ? await poolPort().probe(worker, path)
      : await hostPort().probe(path);
    const metadata = reply.metadata ?? {};
    const make = metadata.make?.trim();
    const model = metadata.model?.trim();
    const camera = model && make && !model.toLowerCase().startsWith(make.toLowerCase())
      ? `${make} ${model}` : model || make;
    const capturedAt = metadata.datetime_original?.trim();
    return {
      ...(capturedAt && { capturedAt }),
      shooting: {
        camera,
        lens: metadata.lens?.trim() || undefined,
        iso: positiveNumber(metadata.iso),
        focalMm: positiveNumber(metadata.focal_mm),
        aperture: positiveNumber(metadata.aperture),
        shutterSeconds: positiveNumber(metadata.shutter_s),
        fileFormat: /\.([a-z0-9]+)$/i.exec(baseName(path))?.[1]?.toUpperCase(),
      },
    };
  } catch {
    return null;
  }
}

function recordPreview(path: string, url: string | null, metadata?: IndexedMetadata | null) {
  const { catalog, thumbs } = store();
  if (!catalog.entries.some((entry) => entry.path === path)) return;
  set({
    ...(url && { thumbs: retainThumbnail(thumbs, path, url) }),
    catalog: { ...catalog, entries: catalog.entries.map((entry) => entry.path === path
      ? { ...entry, ...(url && { thumb: true }), ...metadata } : entry) },
  });
}

let importing = false;
/** Set by cancelImport(); the worker loops check it between previews. */
let importCancelled = false;

let visibleThumbnails = new Map<string, CatalogEntry>();
let gridDemand: readonly CatalogEntry[] = [];
let sampleDemand: readonly CatalogEntry[] = [];
const readingThumbnails = new Set<string>();
const unavailableThumbnails = new Set<string>();

function retainThumbnail(previews: Record<string, string>, path: string, url: string) {
  const next = { ...previews };
  delete next[path];
  next[path] = url;
  let excess = Object.keys(next).length - THUMB_MEMORY_LIMIT;
  if (excess > 0) {
    for (const key of Object.keys(next)) {
      if (visibleThumbnails.has(key)) continue;
      delete next[key];
      if (--excess === 0) break;
    }
  }
  return next;
}

/** Replace the viewport's demand without dropping work that already started. */
export function loadVisibleThumbnails(entries: readonly CatalogEntry[], scope: 'grid' | 'samples' = 'grid'): void {
  if (scope === 'samples') sampleDemand = entries;
  else gridDemand = entries;
  visibleThumbnails = new Map([...sampleDemand, ...gridDemand].map((entry) => [entry.path, entry]));
  for (const path of unavailableThumbnails) if (!visibleThumbnails.has(path)) unavailableThumbnails.delete(path);
  pumpVisibleThumbnails();
}

function pumpVisibleThumbnails() {
  while (readingThumbnails.size < THUMB_CONCURRENCY && store().open && !importing) {
    const entry = [...visibleThumbnails.values()].find(({ path }) =>
      !store().thumbs[path] && !readingThumbnails.has(path) && !unavailableThumbnails.has(path));
    if (!entry) return;
    const { path } = entry;
    readingThumbnails.add(path);
    void (async () => {
      try {
        const data = await catalogPort().thumbRead(path).catch(() => null);
        if (!store().open || !visibleThumbnails.has(path)) return;
        if (data) {
          set({ thumbs: retainThumbnail(store().thumbs, path, base64ToDataUrl(data)) });
        } else {
          // Generate only demanded thumbnails, including an older row with no
          // preview flag. The cache is keyed by path, independently of that flag.
          const url = await readThumb(entry);
          if (url && store().open && visibleThumbnails.has(path)) {
            set({ thumbs: retainThumbnail(store().thumbs, path, url) });
          } else if (!url && visibleThumbnails.has(path)) {
            unavailableThumbnails.add(path);
          }
        }
      } catch {
        if (visibleThumbnails.has(path)) unavailableThumbnails.add(path);
      } finally {
        readingThumbnails.delete(path);
        pumpVisibleThumbnails();
      }
    })();
  }
}

// ---- library scope -------------------------------------------------------
// The last folder/collection the user was in, persisted so a launch (or a
// return from the editor) does not drop them into All Photographs.

function scopeString(filters: LibraryFilters): string {
  if (filters.folder) return `folder:${filters.folder}`;
  if (filters.collectionId) return `collection:${filters.collectionId}`;
  if (filters.smartId) return `smart:${filters.smartId}`;
  return 'all';
}

function persistLibraryScope() {
  const scope = scopeString(store().filters);
  if (settingsStore.getState().libraryScope !== scope) settingsStore.getState().set('libraryScope', scope);
}

/** Resolve a saved scope against the catalogue; `null` when it no longer exists. */
function resolveLibraryScope(catalog: Catalog, raw: string): Partial<LibraryFilters> | null {
  if (raw.startsWith('folder:')) {
    const folder = raw.slice('folder:'.length);
    const exists = !!folder && catalog.entries.some(entry => !entry.sample && folderContains(folder, entry.folder));
    return exists ? { folder, collectionId: null, smartId: null } : null;
  }
  if (raw.startsWith('collection:')) {
    const id = raw.slice('collection:'.length);
    return catalog.collections.some((c) => c.id === id) ? { collectionId: id, folder: null, smartId: null } : null;
  }
  if (raw.startsWith('smart:')) {
    const id = raw.slice('smart:'.length);
    return catalog.smartCollections.some((c) => c.id === id) ? { smartId: id, folder: null, collectionId: null } : null;
  }
  return null;
}

/** The folder added most recently: the default when no scope is usable. */
function latestImportScope(catalog: Catalog): Partial<LibraryFilters> | null {
  const folders = new Set(libraryPhotos(catalog.entries).map(e => folderKey(e.folder)));
  const latest = [...catalog.folders].sort((a, b) => b.addedAt - a.addedAt).find(f => folders.has(folderKey(f.path)));
  return latest ? { folder: latest.path, collectionId: null, smartId: null } : null;
}

/** Boot opens the saved folder/collection; an explicit `all` still prefers the
 *  latest import, because All Photographs is exactly what the user asked to
 *  avoid on launch. */
function bootLibraryFilters(catalog: Catalog): LibraryFilters {
  const saved = resolveLibraryScope(catalog, settingsStore.getState().libraryScope);
  const scope = saved ?? latestImportScope(catalog);
  return scope ? { ...FILTERS_DEFAULT, ...scope } : { ...FILTERS_DEFAULT };
}

let bootTask: Promise<void> | null = null;

let refreshing = false;
let editingProject = false;
export function holdProjectForm(open: boolean) { editingProject = open; }

/** Never replace an in-flight import, unsaved form or queued local change. */
export async function refreshAgentProjects() {
  const { catalog } = store();
  const clean = () => store().ready && !store().busy && !editingProject &&
    store().catalog === catalog && store().persistedCatalog === catalog;
  const port = catalogPort();
  if (refreshing || !port.agentRevision || !clean()) return;
  refreshing = true;
  try {
    const revision = await port.agentRevision();
    if (revision > (catalog.agentRevision ?? 0) && clean()) {
      const next = await port.load();
      if (next.agentRevision === revision && clean()) set({ catalog: next, persistedCatalog: next, browseResult: null });
    }
  } finally { refreshing = false; }
}

/** The grid loads cached thumbnails once their cards enter its virtual window. */
export function bootLibrary(): Promise<void> {
  bootTask ??= catalogPort().load().then((catalog) => {
    set({ catalog, persistedCatalog: catalog, browseResult: null, thumbs: {}, ready: true,
      open: catalog.entries.length > 0 || catalog.collections.some((c) => c.project), filters: bootLibraryFilters(catalog) });
  }).finally(() => { bootTask = null; });
  return bootTask;
}

/** Stop after the previews already in flight. Remaining entries load in view. */
export function cancelImport(): void {
  importCancelled = true;
}

function reconcileSampleSelection() {
  const { catalog, selection, anchor, referencePath, filters } = store();
  const samples = new Set(catalog.entries.filter(e => e.sample).map(e => e.path));
  const remaining = selection.filter(path => !samples.has(path));
  set({
    selection: remaining,
    anchor: anchor && samples.has(anchor) ? remaining.at(-1) ?? null : anchor,
    referencePath: referencePath && samples.has(referencePath) ? null : referencePath,
  });
  if (filters.folder && !resolveLibraryScope(catalog, scopeString(filters))) showAllPhotographs();
}

export async function changeSamples(paths: readonly string[], change: SampleChange) {
  const previous = store().catalog;
  if (store().busy) throw new Error(t('samples.busy'));
  const catalog = updateSamples(previous, paths, change);
  set({ catalog, error: null });
  await persistEntries(paths);
  if (store().persistedCatalog !== catalog) {
    if (store().catalog === catalog) set({ catalog: previous });
    throw new Error(store().error || t('samples.failed'));
  }
  reconcileSampleSelection();
}

async function saveProjects(catalog: Catalog) {
  if (catalog === store().catalog) return 'unchanged' as const;
  set({ catalog });
  return persist();
}

export async function saveProject(name: string, brief: string, plan: { id?: string; title: string }[], id?: string, references: string[] = []) {
  const current = store().catalog;
  const existing = current.collections.find((c) => c.id === id);
  if (!name.trim() || (id && !existing?.project)) return null;
  const shots: CreativeProject['shots'] = [];
  for (const item of plan) {
    const previous = existing?.project?.shots.find((s) => s.id === item.id);
    if (!item.title.trim()) {
      if (previous?.paths.length) return null;
      continue;
    }
    shots.push({ id: previous?.id ?? crypto.randomUUID(), title: item.title.trim(), paths: previous?.paths ?? [] });
  }
  if (!shots.length || existing?.project?.shots.some((s) => s.paths.length && !shots.some((v) => v.id === s.id))) return null;
  const { catalog, collection } = existing ? { catalog: current, collection: existing } : createCollection(current, name, []);
  if (!collection) return null;
  const project = { ...existing?.project, brief: brief.trim(), shots, outputs: existing?.project?.outputs ?? [] };
  const updated = { ...catalog, collections: catalog.collections.map((c) => c.id === collection.id
    ? { ...c, name: name.trim(), project } : c) };
  await saveProjects(references.length ? updateSamples(updated, references, { action: 'link', projectId: collection.id }) : updated);
  return store().persistedCatalog?.collections.find((c) => c.id === collection.id)?.project === project ? collection.id : null;
}

export async function assignProjectPhotos(target: ProjectTarget, paths = store().selection) {
  await saveProjects(linkShot(store().catalog, target, paths));
}

export type PostConflict = {
  revision: number;
  channels: Channel[];
  saved: PostDrafts;
};

type PostReview = 'independent' | {
  inspect: (conflict: PostConflict) => void;
  accepted?: PostConflict;
};

/** Read only an existing database. Keep changed local references at their old
 * versions until the user inspects and chooses each replacement. */
export async function reloadPostDrafts(id: string, local: PostDrafts, review?: PostReview): Promise<PostDrafts | null> {
  const { catalog } = store();
  const clean = () => store().ready && !store().busy && store().catalog === catalog &&
    store().persistedCatalog === catalog;
  const previous = catalog.collections.find(c => c.id === id)?.project;
  const port = catalogPort();
  if (!previous || !clean() || !port.agentRevision) return null;
  const revision = await port.agentRevision();
  if (!clean() || !revision || revision <= (catalog.agentRevision ?? 0)) return null;
  const next = await port.load('existing');
  const latest = next.collections.find(c => c.id === id)?.project;
  if (!latest || next.agentRevision !== revision || !clean()) return null;

  // A retry is safe only for independent channel edits, never for a change
  // to the photos, project plan, marks or a channel edited in both places.
  if (review === 'independent' && (!jsonEqual({ ...previous, drafts: null }, { ...latest, drafts: null })
    || jsonEqual(previous.drafts, latest.drafts))) return null;
  const expected = readDrafts(previous.drafts, latest.outputs);
  const merged = { ...latest.drafts };
  const channels: Channel[] = [];
  for (const channel of CHANNELS) {
    const draft = local[channel];
    if (!draft || jsonEqual(draft, previous.drafts?.[channel])) continue;
    if (!jsonEqual(expected[channel], latest.drafts?.[channel])) channels.push(channel);
    merged[channel] = draft;
  }
  const conflict = { revision, channels, saved: latest.drafts ?? {} };
  if (channels.length) {
    if (!review || review === 'independent') return null;
    if (!jsonEqual(review.accepted, conflict)) {
      review.inspect(conflict);
      return null;
    }
  } else if (review && review !== 'independent' && review.accepted) return null;
  set({ catalog: next, persistedCatalog: next, browseResult: null, error: null });
  return merged;
}

export async function savePostDrafts(id: string, drafts: PostDrafts, visible?: FinishedPhoto[],
  onRebase?: (merged: PostDrafts) => void): Promise<boolean> {
  const prior = store().catalog.collections.find(c => c.id === id)?.project?.drafts;
  const shown = visible && new Map(visible.map(o => [o.path, o.exportedAt]));
  const refs: OutputRef[] = [];
  for (const channel of CHANNELS) {
    for (const file of drafts[channel]?.media ?? []) {
      // An already saved, unavailable reference may be retained with its
      // original caption. It cannot be added to any other channel.
      if (shown && shown.get(file.path) !== file.exportedAt && prior?.[channel]?.media.some(
        old => old.path === file.path && old.exportedAt === file.exportedAt)) continue;
      refs.push(file);
    }
  }
  const result = await updatePost(id, refs, project => ({ ...project, drafts: readDrafts(drafts, project.outputs) }));
  if (result !== 'stale' || !onRebase) return result === true;
  const merged = await reloadPostDrafts(id, drafts, 'independent').catch(() => null);
  if (!merged) return false;
  // Keep the form on the same baseline even if a second writer wins again.
  onRebase(merged);
  return savePostDrafts(id, merged, visible);
}

export async function savePublication(id: string, files: PostDraft['media'], channel: Channel, published: boolean) {
  return await updatePost(id, files, (project) => markPublication(project, files, channel, published)) === true;
}

async function updatePost(id: string, refs: OutputRef[], change: (current: CreativeProject) => CreativeProject | null) {
  const catalog = store().catalog;
  const current = catalog.collections.find((c) => c.id === id);
  if (!current?.project || !await verifyMedia(id, current.project, refs) || catalog !== store().catalog) return false;
  const project = change(current.project);
  if (!project) return false;
  const result = await saveProjects({ ...catalog, collections: catalog.collections.map((c) => c.id === id ? { ...c, project } : c) });
  if (result === 'stale' && store().catalog === catalog) return 'stale' as const;
  return store().persistedCatalog?.collections.find((c) => c.id === id)?.project === project;
}

/** Load only the selected export for layout review. Never substitute the RAW thumbnail. */
export async function previewOutput(id: string, output: FinishedPhoto,
  onMismatch: (path: string, state: ContentStatus) => void, edge = 640) {
  const check = async () => {
    const state = (await inspectOutputs(id, [output])).get(output.path) ?? 'unknown';
    if (state !== 'matched') onMismatch(output.path, state);
    return state === 'matched';
  };
  if (!await check()) return null;
  const image = await hostPort().thumbnail(output.path, edge, false).catch(() => null);
  if (!await check() || !image) return null;
  return image.format === 'rgba8' && image.width > 0 && image.height > 0
    && image.data.length === image.width * image.height * 4 ? image : null;
}

// Keep batches in receipt order even when file checks finish out of order.
let registrations = Promise.resolve();
// One batch's observations for its receipt only. Never use them as permission
// to inspect a path later or as input to the next project save.
export type ProjectCheck = 'verified' | 'rejected' | 'unverified' | 'changed' | 'uncertain';
export function saveProjectOutputs(outputs: readonly FinishedPhoto[], checks?: Map<string, ProjectCheck>) {
  const result = registrations.then(() => registerProjectOutputs(outputs, checks));
  registrations = result.then(() => {}, () => {});
  return result;
}

async function registerProjectOutputs(outputs: readonly FinishedPhoto[], checks?: Map<string, ProjectCheck>) {
  const { catalog } = store();
  const members = new Set(catalog.collections.flatMap(c => c.project ? c.paths : []));
  const files = availableMedia([...outputs].reverse());
  const latest = new Map(files.map(o => [pathKey(o.path), o]));
  const linked = outputs.filter(o => members.has(o.source) && sameReceipt(o, latest.get(pathKey(o.path))));
  if (!linked.length) return 'unchanged' as const;
  for (const o of linked) checks?.set(o.path, 'uncertain');

  // Check the writer's receipt before replacing any previous association.
  // Never fall back to an earlier lane at a conflicting destination.
  const pending = await inspectOutputs(null, availableMedia(linked));
  if (store().catalog !== catalog) return 'unconfirmed' as const;
  const accepted = linked.filter(o => pending.get(o.path) === 'matched');
  for (const o of linked) {
    const state = pending.get(o.path);
    if (state !== 'matched') checks?.set(o.path, state === 'changed' ? 'rejected' : 'unverified');
  }
  if (!accepted.length) return 'unconfirmed' as const;
  const next = recordOutputs(catalog, accepted);
  const result = await saveProjects(next);
  if (result === 'unconfirmed' || result === 'stale') return 'unconfirmed' as const;
  // Do not treat a previous optimistic save or a file changed during persistence as confirmed.
  // A file linked to several projects must pass in every one. Keep a
  // mismatch even if a later check of the same path succeeds.
  const readback = new Map<string, ContentStatus>();
  for (const c of next.collections) {
    if (!c.project) continue;
    const sources = new Set(c.paths);
    const keys = new Set(accepted.filter(o => sources.has(o.source)).map(o => o.path));
    if (!keys.size) continue;
    const registered = availableMedia(c.project.outputs).filter(o => keys.has(o.path) &&
      o.contentSha256 === latest.get(pathKey(o.path))?.contentSha256);
    const states = await inspectOutputs(c.id, registered);
    for (const path of keys) {
      const prior = readback.get(path);
      const state = states.get(path) ?? 'unknown';
      if (!prior || prior === 'matched' || state === 'changed') readback.set(path, state);
    }
  }
  for (const [path, state] of readback) {
    if (state !== 'unknown') checks?.set(path, state === 'matched' ? 'verified' : 'changed');
  }
  return accepted.length === linked.length && accepted.every(o => readback.get(o.path) === 'matched')
    ? result : 'unconfirmed' as const;
}

/** Import the given files or folders (folders are expanded by the platform). */
export async function importPaths(paths: string[], format: ImportFormat = 'all', target?: ProjectTarget): Promise<void> {
  await importCatalogPaths(paths, format, target);
}

export async function importSampleFiles(paths: string[], projectId?: string): Promise<string[]> {
  const samples = await importCatalogPaths(paths, 'all', { samples: true, projectId });
  if (!samples) throw new Error(store().error || t('samples.failed'));
  return samples;
}

async function importCatalogPaths(paths: string[], format: ImportFormat, target?: ProjectTarget | { samples: true; projectId?: string }) {
  if (paths.length === 0 || importing) return;
  importing = true;
  importCancelled = false;
  set({ busy: t('library.importing'), progress: null, error: null, failures: [] });
  let poolWorkers = 0;
  try {
    await bootTask;
    const files = (await platform().expandPaths(paths)).filter((file) => matchesImportFormat(file.path, format));
    if (files.length === 0) {
      set({ error: format === 'all' ? t('library.noSupportedPhotosFound')
        : t('library.noPhotosFound', { value: format.toUpperCase() }) });
      return;
    }
    const first = files[0];
    if (!first) return;
    const folder = first.path.replace(/[\\/][^\\/]+$/, '');
    const before = store().catalog;
    const { catalog: imported, added } = addImportedFiles(before, folder, files);
    const requested = new Set(files.map((file) => file.path.toLowerCase()));
    // Mark references before publishing or saving the import, including paths
    // already in the catalog. Never open the reference folder in the grid.
    let catalog = imported;
    let samples: string[] | undefined;
    if (target && 'samples' in target) {
      samples = imported.entries.filter(e => requested.has(e.path.toLowerCase())).map(e => e.path);
      catalog = updateSamples(imported, samples, target.projectId
        ? { action: 'link', projectId: target.projectId } : { action: 'add' });
    } else if (target) {
      catalog = linkShot(imported, target, files.map(file => file.path));
    }
    const pending = catalog.entries.filter((entry) => requested.has(entry.path.toLowerCase())
      && (!entry.shooting || (!entry.thumb && !store().thumbs[entry.path])));
    const total = pending.length;
    const progressText = (done: number) => t('library.readingPreviews', { done, total });
    set({ catalog, busy: progressText(0), progress: { done: 0, total } });
    const wantPool = total >= IMPORT_POOL_MIN && poolPort().available();
    if (wantPool) {
      try {
        poolWorkers = (await poolPort().ensure(Math.min(poolPort().maxWorkers, Math.max(2, Math.ceil(total / 40))))).workers;
        platform().log('info', `thumbnail pool: ${poolWorkers} worker(s) for ${total} preview(s)`);
      } catch (e) {
        platform().log('warn', `thumbnail pool unavailable: ${String(e)}`);
        poolWorkers = 0;
      }
    }
    const workers = poolWorkers > 1 ? poolWorkers : Math.min(THUMB_CONCURRENCY, total);
    let done = 0;
    let next = 0;
    const failures: string[] = [];
    const worker = async (lane: number) => {
      const laneWorker = poolWorkers > 1 ? lane % poolWorkers : null;
      for (;;) {
        if (importCancelled) return;
        const index = next++;
        if (index >= total) return;
        const entry = pending[index];
        if (!entry) return;
        try {
          const needsPreview = !entry.thumb && !store().thumbs[entry.path];
          const url = needsPreview ? await readThumb(entry, laneWorker).catch(() => null) : null;
          const metadata = entry.shooting ? null : await readShootingMetadata(laneWorker, entry.path);
          recordPreview(entry.path, url, metadata);
          if (needsPreview && !url) {
            failures.push(entry.path);
            if (visibleThumbnails.has(entry.path)) unavailableThumbnails.add(entry.path);
          }
        } catch {
          // A file the host cannot preview stays in the catalog without a thumb.
          failures.push(entry.path);
        } finally {
          done += 1;
          set({ busy: progressText(done), progress: { done, total } });
        }
      }
    };
    await Promise.all(Array.from({ length: workers }, (_v, lane) => worker(lane)));
    const lastAdded = samples ? null : added.at(-1);
    set({
      failures: [...new Set(failures)],
      selection: lastAdded ? [lastAdded.path] : store().selection,
      anchor: lastAdded ? lastAdded.path : store().anchor,
      ...(importCancelled ? { error: 'Import stopped; the remaining previews load when the folder is opened.' } : {}),
    });
    const snapshot = store().catalog;
    await persist();
    if (samples) {
      if (store().persistedCatalog !== snapshot) {
        if (store().catalog === snapshot) set({ catalog: before });
        return;
      }
      reconcileSampleSelection();
      return samples;
    }
    if (target && 'shotId' in target && catalog !== imported) setFilters({ ...FILTERS_DEFAULT, collectionId: target.projectId });
    else if (added.length > 0) showFolder(folder);
    if (store().open) void refreshEditedBadges();
  } catch (e) {
    set({ error: `Import failed: ${String(e)}` });
  } finally {
    if (poolWorkers > 1) {
      await poolPort().shutdown().catch((e) => platform().log('error', `thumbnail pool shutdown: ${String(e)}`));
    }
    importing = false;
    set({ busy: null, progress: null });
    pumpVisibleThumbnails();
    importCancelled = false;
  }
}

/** Remove the selection from the catalog (originals are not touched). */
export async function removeFromCatalog(paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  for (const path of paths) {
    await catalogPort().thumbRemove(path).catch(() => undefined);
  }
  const thumbs = { ...store().thumbs };
  for (const path of paths) delete thumbs[path];
  const removed = new Set(paths.map((p) => p.toLowerCase()));
  const membershipChanged = store().catalog.collections.some((c) => c.paths.some((p) => removed.has(p)));
  set({ catalog: removeEntries(store().catalog, paths), thumbs, selection: [], anchor: null });
  // The incremental entry delete does not rewrite collection JSON.
  if (membershipChanged) await persist();
  else await persistDeletedEntries(paths);
}


/** Rename one photograph on disk; the catalog, sidecar and preview follow it. */
export async function renameEntryFile(path: string, newName: string): Promise<void> {
  const name = newName.trim();
  if (!name) return;
  if (/[\\/:*?"<>|]/.test(name)) {
    set({ error: 'File names cannot contain \\ / : * ? " < > |.' });
    return;
  }
  const entry = store().catalog.entries.find((e) => e.path === path);
  if (!entry) {
    set({ error: 'This photograph is not in the catalog.' });
    return;
  }
  // Renaming the open frame would leave the editor writing to the old path.
  if (currentSelection() === path) {
    set({ error: 'Close the photograph in Develop before renaming it.' });
    return;
  }
  const extension = entry.name.match(/\.[^.]+$/)?.[0] ?? '';
  let target = joinPath(entry.folder, name);
  if (extension && !target.toLowerCase().endsWith(extension.toLowerCase())) target += extension;
  if (target.toLowerCase() === path.toLowerCase()) return;
  set({ error: null });
  try {
    await platform().renameImage(path, target);
  } catch (e) {
    set({ error: `Could not rename: ${String(e)}` });
    return;
  }
  // The preview store is keyed by path, so move it with the file.
  const cached = store().thumbs[path];
  const disk = !cached ? await catalogPort().thumbRead(path).catch(() => null) : null;
  const dataUrl = cached ?? (disk ? base64ToDataUrl(disk) : null);
  if (dataUrl) {
    try {
      const base64 = dataUrl.slice(dataUrl.indexOf(',') + 1);
      const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
      await catalogPort().thumbSave(target, bytes);
      await catalogPort().thumbRemove(path).catch(() => undefined);
    } catch {
      // A missing preview is recoverable: hydration regenerates it.
    }
  }
  const thumbs = { ...store().thumbs };
  delete thumbs[path];
  if (dataUrl) thumbs[target] = dataUrl;
  const selection = store().selection.map((p) => (p === path ? target : p));
  const anchor = store().anchor === path ? target : store().anchor;
  set({ catalog: renameEntry(store().catalog, path, target), thumbs, selection, anchor });
  await persist();
}

/** One atomic catalog write, including mixed original flags during undo. */
export async function applyReviewMarks(marks: Map<string, { rating: Rating; flag: Flag }>) {
  const { catalog, persistedCatalog, busy } = store();
  if (busy || catalog !== persistedCatalog) throw new Error('Library changes are pending');
  const entries = catalog.entries.map(e => marks.has(e.path) ? { ...e, ...marks.get(e.path)! } : e);
  const next = { ...catalog, entries };
  set({ catalog: next });
  await persistEntries([...marks.keys()]);
  if (store().persistedCatalog !== next) {
    if (store().catalog === next) set({ catalog });
    throw new Error(store().error ?? 'Library changed during save. Check live-state.');
  }
  // A later manual rating may already be in the UI while this save completes.
  return entries.filter(entry => marks.has(entry.path));
}

export async function setRating(rating: Rating, paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  set({ catalog: updateEntries(store().catalog, paths, { rating }) });
  await persistEntries(paths);
}

export async function setFlag(flag: Flag, paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  set({ catalog: updateEntries(store().catalog, paths, { flag }) });
  await persistEntries(paths);
}

export async function toggleKeyword(keyword: string, paths: string[] = store().selection): Promise<void> {
  const word = keyword.trim();
  if (!word || paths.length === 0) return;
  const targets = new Set(paths);
  const catalog = store().catalog;
  const entries = catalog.entries.map((e) => {
    if (!targets.has(e.path)) return e;
    const has = e.keywords.includes(word);
    return { ...e, keywords: has ? e.keywords.filter((k) => k !== word) : [...e.keywords, word] };
  });
  set({ catalog: { ...catalog, entries } });
  await persistEntries(paths);
}

export async function markEdited(paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  set({ catalog: updateEntries(store().catalog, paths, { edited: true }) });
  await persistEntries(paths);
}

export async function indexPortraitEdits(saved: Map<string, Sidecar | null>) {
  const { catalog } = store();
  const entries = catalog.entries.map(entry => {
    const value = saved.get(entry.path);
    if (value === undefined) return entry;
    return { ...entry, edited: !!value, filmStock: value ? recipeFilm(value) : null };
  });
  set({ catalog: { ...catalog, entries } });
  await persistEntries([...saved.keys()]);
}

let refreshingEditedBadges = false;

function recipeFilm(recipe: Sidecar): string | null {
  return recipe.noFilm || recipe.futureSchemaVersion ? null : recipe.params.filmStock || null;
}

function persistRecipeIndex(films: ReadonlyMap<string, string | null>, onlyMissing = false): Promise<void> {
  const { catalog } = store();
  const paths: string[] = [];
  const entries = catalog.entries.map((entry) => {
    const filmStock = films.get(entry.path);
    if (filmStock === undefined || (onlyMissing && entry.filmStock !== undefined)
        || (entry.edited && entry.filmStock === filmStock)) return entry;
    paths.push(entry.path);
    return { ...entry, filmStock, edited: true };
  });
  if (!paths.length) return Promise.resolve();
  set({ catalog: { ...catalog, entries } });
  return persistEntries(paths);
}

/** Check older sidecars in bounded groups without blocking first paint. */
export async function refreshEditedBadges(): Promise<void> {
  if (refreshingEditedBadges || !store().open) return;
  refreshingEditedBadges = true;
  const pending = store().catalog.entries.filter((entry) => entry.filmStock === undefined);
  const films = new Map<string, string | null>();
  try {
    for (let offset = 0; offset < pending.length && store().open; offset += THUMB_CONCURRENCY) {
      await Promise.all(pending.slice(offset, offset + THUMB_CONCURRENCY).map(async ({ path }) => {
        const raw = await platform().sidecarLoad(path).catch(() => null);
        if (raw) films.set(path, recipeFilm(decodeSidecar(raw)));
      }));
    }
    if (films.size) await persistRecipeIndex(films, true);
  } finally {
    refreshingEditedBadges = false;
  }
}

export function selectVisiblePaths(paths: string[]) {
  const allowed = new Set(visibleEntries().map(e => e.path));
  if (paths.some(p => !allowed.has(p))) throw new Error('Photo is outside current view');
  set({ selection: [...paths], anchor: paths.at(-1) ?? null });
}

export function selectOnly(path: string) {
  set({ selection: [path], anchor: path });
}

export function selectRange(path: string) {
  const s = store();
  const visible = visibleEntries();
  const anchor = s.rangeOrigin ?? s.anchor ?? visible[0]?.path ?? path;
  const from = visible.findIndex((e) => e.path === anchor);
  const to = visible.findIndex((e) => e.path === path);
  if (from < 0 || to < 0) {
    selectOnly(path);
    return;
  }
  const [lo, hi] = from <= to ? [from, to] : [to, from];
  set({ selection: visible.slice(lo, hi + 1).map((e) => e.path), anchor: path, rangeOrigin: anchor });
}

export function toggleSelection(path: string) {
  const s = store();
  const has = s.selection.includes(path);
  set({ selection: has ? s.selection.filter((p) => p !== path) : [...s.selection, path], anchor: path });
}

export function selectAll() {
  const { anchor, rangeOrigin } = store();
  const selection = visibleEntries().map(entry => entry.path);
  // Select-all changes membership, not the already highlighted photograph.
  set({
    selection,
    anchor: anchor && selection.includes(anchor) ? anchor : selection[0] ?? null,
    rangeOrigin: rangeOrigin && selection.includes(rangeOrigin) ? rangeOrigin : null,
  });
}

export function clearSelection() {
  set({ selection: [], anchor: null });
}

export function setLibraryReference(path: string | null) {
  if (path === null || store().catalog.entries.some((entry) => entry.path === path)) set({ referencePath: path });
}

export function setFilters(patch: Partial<LibraryFilters>) {
  const { filters, catalog } = store();
  set({ filters: { ...filters, ...patch } });
  if ('collectionId' in patch && patch.collectionId !== filters.collectionId &&
      catalog.collections.some(c => c.id === filters.collectionId && c.project)) reconcileSampleSelection();
  if ('folder' in patch || 'collectionId' in patch || 'smartId' in patch) persistLibraryScope();
}

export function setSort(sort: SortSetting) {
  set({ sort });
}

let browseGeneration = 0;

/** A saved native view can query candidates from SQLite; custom and smart
 * filters still use the catalogue model. Local results are immediately
 * available while IPC is in flight or when there are unsaved changes. */
export async function refreshCatalogBrowse(): Promise<void> {
  const generation = ++browseGeneration;
  const { catalog, filters, open, persistedCatalog, browseResult } = store();
  if (browseResult && (browseResult.catalog !== catalog || browseResult.filters !== filters || !open)) {
    set({ browseResult: null });
  }
  const port = catalogPort();
  if (!open || catalog !== persistedCatalog || !port.supportsNativeQuery?.()) return;
  if (filters.smartId || filters.keyword || filters.search.trim()) return;
  const { folder, ratingMin, collectionId, flag, label, editedOnly, lens, iso, filmStock } = filters;
  const hasFlag = flag !== 'all';
  const hasLabel = label !== 'all';
  if (!folder && !ratingMin && !collectionId && !hasFlag && !hasLabel && !editedOnly && !lens && iso === undefined && !filmStock) return;
  if (collectionId && !catalog.collections.some((collection) => collection.id === collectionId)) return;
  const query: CatalogQuery = { limit: 500,
    ...(folder ? { folder } : {}),
    ...(ratingMin ? { ratingMin } : {}),
    ...(hasFlag ? { flag } : {}),
    ...(hasLabel ? { label } : {}),
    ...(editedOnly ? { editedOnly: true } : {}),
    ...(collectionId ? { collectionId } : {}),
    ...(lens ? { lens } : {}),
    ...(iso !== undefined ? { iso } : {}),
    ...(filmStock ? { filmStock } : {}),
  };
  const current = () => {
    const live = store();
    return generation === browseGeneration && live.open && live.catalog === catalog &&
      live.persistedCatalog === catalog && live.filters === filters;
  };
  const paths = new Set<string>();
  const cursors = new Set<string>();
  try {
    let after: string | null = null;
    do {
      const page = await port.query(after === null ? query : { ...query, after });
      if (!current()) return;
      for (const entry of page.entries) paths.add(entry.path);
      after = page.nextCursor;
      if (after !== null) {
        if (cursors.has(after)) return; // Old/damaged IPC replies cannot loop.
        cursors.add(after);
      }
    } while (after !== null);
    set({ browseResult: { catalog, filters, paths } });
  } catch {
    // An older shell, failed DB or inconsistent page leaves the same local view.
  }
}

let visibleCache: {
  catalog: Catalog; filters: LibraryFilters; sort: SortSetting;
  paths: Set<string> | null; entries: CatalogEntry[];
} | undefined;

/** Canonical ordering shared by the grid, ranges, keyboard and editor/export. */
export function visibleEntries(state = store()): CatalogEntry[] {
  const { catalog, filters, sort, browseResult } = state;
  const paths = browseResult?.catalog === catalog && browseResult.filters === filters ? browseResult.paths : null;
  if (visibleCache?.catalog === catalog && visibleCache.filters === filters && visibleCache.sort === sort &&
      visibleCache.paths === paths) return visibleCache.entries;
  // Use the exact same entry objects/insertion order as the in-memory view:
  // sort ties and optimistic metadata must not depend on SQLite path order.
  const source = sourceEntries(catalog, filters);
  const candidates = paths ? source.filter((entry) => paths.has(entry.path)) : filterEntries(source, filters);
  const entries = sortEntries(candidates, sort);
  visibleCache = { catalog, filters, sort, paths, entries };
  return entries;
}

/** Show the whole catalog (clears folder, collection and smart-collection scopes). */
export function showAllPhotographs() {
  showFolder(null);
}

export function showFolder(folder: string | null) {
  setFilters({ folder, collectionId: null, smartId: null });
}

export function showCollection(id: string) {
  setFilters({ collectionId: id, smartId: null, folder: null });
}

export function showSmartCollection(id: string) {
  setFilters({ smartId: id, collectionId: null, folder: null });
}

export async function setColorLabel(label: ColorLabel, paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  set({ catalog: updateEntries(store().catalog, paths, { label }) });
  await persistEntries(paths);
}

/** Edit title/caption/keywords for one entry (metadata panel). */
export async function setEntryMetadata(
  path: string,
  patch: { title?: string; caption?: string; keywords?: string[] },
): Promise<void> {
  const entry = store().catalog.entries.find((e) => e.path === path);
  if (!entry) return;
  const keywords = patch.keywords
    ? [...new Set(patch.keywords.map((k) => k.trim()).filter(Boolean))]
    : entry.keywords;
  set({ catalog: updateEntries(store().catalog, [path], { ...patch, keywords }) });
  await persistEntries([path]);
}

export async function importCatalogXmp(path: string, source?: string): Promise<boolean> {
  try {
    const text = source ? await platform().readXmp(source) : await platform().pickXmp(t('library.importXmpMetadata'));
    if (text === null || !store().catalog.entries.some((entry) => entry.path === path)) return false;
    const fields = decodeXmp(text);
    if (!Object.keys(fields).length) throw new Error(t('library.noSupportedMetadataFields'));
    set({ catalog: updateEntries(store().catalog, [path], fields) });
    await persistEntries([path]);
    return true;
  } catch (error) {
    set({ error: t('library.couldNotImportXmp', { value: String(error) }) });
    return false;
  }
}

export async function exportCatalogXmp(path: string, destination?: string): Promise<boolean> {
  const entry = store().catalog.entries.find((item) => item.path === path);
  if (!entry) return false;
  try {
    const filename = entry.name.replace(/\.[^.]+$/, '') + '.xmp';
    const target = destination ?? await platform().pickSave(t('library.exportXmpMetadata'), filename, 'xmp');
    if (!target) return false;
    await platform().writeXmp(target, encodeXmp(entry));
    return true;
  } catch (error) {
    set({ error: t('library.couldNotSaveANewXmpFile', { value: String(error) }) });
    return false;
  }
}

export async function createCollectionFromSelection(name: string, paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  const { catalog, collection } = createCollection(store().catalog, name, paths);
  if (!collection) return;
  set({ catalog, filters: { ...store().filters, collectionId: collection.id, smartId: null, folder: null } });
  persistLibraryScope();
  await persist();
}

export async function deleteCollectionById(id: string): Promise<void> {
  const filters = store().filters.collectionId === id ? { ...store().filters, collectionId: null } : store().filters;
  set({ catalog: deleteCollection(store().catalog, id), filters });
  await persist();
}

export async function renameCollectionById(id: string, name: string): Promise<void> {
  set({ catalog: renameCollection(store().catalog, id, name) });
  await persist();
}

export async function addSelectionToCollection(id: string, paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  set({ catalog: setCollectionMembership(store().catalog, id, paths, true) });
  await persist();
}

export async function removeSelectionFromCollection(id: string, paths: string[] = store().selection): Promise<void> {
  if (paths.length === 0) return;
  set({ catalog: setCollectionMembership(store().catalog, id, paths, false) });
  await persist();
}

export async function createSmartCollectionFromFilters(name: string): Promise<void> {
  const { catalog, smart } = createSmartCollection(store().catalog, name, store().filters);
  if (!smart) return;
  set({ catalog, filters: { ...store().filters, smartId: smart.id, collectionId: null, folder: null } });
  persistLibraryScope();
  await persist();
}

export async function deleteSmartCollectionById(id: string): Promise<void> {
  const filters = store().filters.smartId === id ? { ...store().filters, smartId: null } : store().filters;
  set({ catalog: deleteSmartCollection(store().catalog, id), filters });
  await persist();
}

export async function renameSmartCollectionById(id: string, name: string): Promise<void> {
  set({ catalog: renameSmartCollection(store().catalog, id, name) });
  await persist();
}

/** Apply the editor's shared settings groups to each target's saved edits. */
export async function syncDevelopSettings(paths: string[] = store().selection): Promise<void> {
  const source = paths[paths.length - 1];
  if (paths.length < 2 || !source || store().busy) return;
  const allowed = () => {
    if (flowStore.getState().source) return false;
    if (!store().open) return true;
    const visible = new Set(visibleEntries().map(entry => entry.path));
    return paths.every(path => visible.has(path));
  };
  if (!allowed()) {
    set({ error: t('flow.blocked') });
    return;
  }
  const targets = [...new Set(paths.filter((path) => path !== source))];
  const selection = store().selection.slice();
  const initial = paths.slice();
  const valid = () => allowed() && jsonEqual(store().selection, selection) && jsonEqual(paths, initial) && !hasOpenDraft(source);
  if (!valid()) {
    set({ error: t('clipboard.saveFirst') });
    return;
  }
  const progress = (done: number) => t('library.syncingSettings', { done, value: targets.length });
  set({ busy: progress(0), error: null });
  const saved = new Map<string, string | null>();
  const failed: string[] = [];
  try {
    const sourceSnapshot = structuredClone(await readPreviewSnapshot(source));
    const rawSource = sourceSnapshot.raw;
    if (!rawSource) {
      set({ error: t('library.theAnchorPhotographHasNoSavedEdits') });
      return;
    }
    if (typeof rawSource !== 'object' || Array.isArray(rawSource)) {
      set({ error: t('clipboard.unavailable') });
      return;
    }
    const settings = decodeSidecar(rawSource);
    const hostState = await hostPort().state().catch(() => null);
    const versions = (hostState?.phase === 'ready' ? hostState.hello.process_versions : undefined) ?? legacyProcessVersions;
    if (!safeSource(settings, versions, isPairPath(source))) {
      set({ error: t('library.cannotSyncSettingsFromAnUnsupportedSidecar') });
      return;
    }
    const clip: SettingsClip = { groups: [...DEFAULT_CLIPBOARD_GROUPS], settings, sourceName: baseName(source) };
    const checks = checkMaterials(clip);
    if (checks && !await checks.catch(() => false)) {
      set({ error: t('clipboard.unavailable') });
      return;
    }
    for (const [index, path] of targets.entries()) {
      try {
        if (!valid()) {
          set({ error: t('clipboard.reviewAgain') });
          break;
        }
        if (editorOwns(path)) throw new Error(t('clipboard.saveFirst'));
        const { raw, token } = await readEditSnapshot(path);
        if (editorOwns(path)) throw new Error(t('clipboard.saveFirst'));
        if (raw !== null && (!raw || typeof raw !== 'object' || Array.isArray(raw))) throw new Error(t('clipboard.unavailable'));
        const target = raw === null ? newSidecar() : decodeSidecar(raw);
        const sidecar = project(clip, target, versions, sc => sc, raw === null, isPairPath(path));
        if (!sidecar) {
          set({ busy: progress(index + 1) });
          continue;
        }
        const anchor = await readPreviewSnapshot(source);
        if (!valid() || !jsonEqual(anchor, sourceSnapshot)) {
          set({ error: t('clipboard.reviewAgain') });
          break;
        }
        if (editorOwns(path)) throw new Error(t('clipboard.saveFirst'));
        await saveOffline(path, () => platform().sidecarSave(path, withEditReceipt(sidecar, token)));
        saved.set(path, recipeFilm(decodeSidecar(sidecar)));
      } catch (error) {
        failed.push(`${baseName(path)} (${String(error)})`);
      }
      set({ busy: progress(index + 1) });
    }
    if (saved.size) await persistRecipeIndex(saved);
    if (failed.length) {
      const details = failed.join(' · ');
      const message = t('library.syncedOfPhotographsFailed', { size: saved.size, value: targets.length, details });
      set({ error: [store().error, message].filter(Boolean).join(' · ') });
    }
  } catch (error) {
    set({ error: t('library.couldNotReadSavedEditsFrom', { value: baseName(source), valueNext: String(error) }) });
  } finally {
    set({ busy: null });
  }
}

export function setImportOpen(importOpen: boolean) {
  set({ importOpen, ...(importOpen && { open: true, error: null }) });
}

export function setLibraryOpen(open: boolean) {
  set({ open, ...(!open && { importOpen: false }) });
  if (!open) return;
  // Returning from the editor must not fall back to All Photographs when the
  // catalogue still has the folder/collection the user was browsing.
  const { catalog, filters } = store();
  if (!filters.folder && !filters.collectionId && !filters.smartId) {
    const saved = resolveLibraryScope(catalog, settingsStore.getState().libraryScope);
    if (saved) set({ filters: { ...filters, ...saved } });
  }
}

/**
 * Remember photos opened through the normal open path (folder picker, drop,
 * launch) so they show up in the library without importing them again. The
 * entry is registered immediately. The grid requests its preview in view.
 */
export async function registerOpened(files: FileEntry[], folder: string): Promise<void> {
  if (files.length === 0) return;
  await bootTask;
  const { catalog, added } = addImportedFiles(store().catalog, folder, files);
  if (added.length === 0) return;
  set({ catalog });
  await persist();
}

/**
 * Open the selection in the editor and leave the library. The editor's
 * filmstrip is filled with the whole visible (filtered/sorted) catalog page,
 * with `focusPath` (the clicked photo) open, so browsing continues there.
 */
export async function openSelection(paths: string[] = store().selection, focusPath?: string): Promise<void> {
  if (paths.length === 0) return;
  const wanted = new Set(paths);
  const visible = visibleEntries();
  const collection = visible.length > 0 || store().open ? visible : libraryPhotos(store().catalog.entries).filter((e) => wanted.has(e.path));
  if (collection.length === 0) return;
  const focus = focusPath ?? store().anchor ?? paths[paths.length - 1]!;
  const folder = (collection.find((e) => e.path === focus) ?? collection[0]!).folder;
  const files: FileEntry[] = collection.map((e) => ({ path: e.path, name: e.name, size: e.size, mtime_ms: e.mtimeMs }));
  const browsable = new Set(collection.map((e) => e.path));
  const picked = paths.filter((path) => browsable.has(path));
  const active = picked.includes(focus) ? focus : picked[picked.length - 1];
  if (!active) return;
  set({ open: false, selection: picked, anchor: active });
  await openCollectionFromLibrary(folder, files, active, picked);
}

export function clearError() {
  set({ error: null });
}

/** True when `folder` is or contains `entryFolder` (used by the folder tree). */
export function inFolder(folder: string, entryFolder: string): boolean {
  return folderContains(folder, entryFolder);
}

export function entryName(entry: CatalogEntry): string {
  return entry.name || baseName(entry.path);
}

registerLibraryActions({
  registerOpened, setLibraryOpen,
  marks: () => store().catalog.entries,
  indexSavedRecipe: (path, recipe) => persistRecipeIndex(new Map([[path, recipeFilm(recipe)]])),
});
