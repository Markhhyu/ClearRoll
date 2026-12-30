import { invoke } from '@tauri-apps/api/core';
import type { DisplayImage } from '@shared/displayImage';
import { jsonEqual } from '@shared/params';
import { folderGroups, libraryPhotos, type CatalogEntry, type Flag, type Rating } from '@shared/catalog';
import { bursts } from '@shared/liveReview';
import { type AutoPortrait, type Portrait, portraitLayers } from '@shared/portraitLight';
import { readEditSnapshot } from '../state/editSnapshot';
import { previewPortrait } from '../state/portraitLight';
import { scanPortraits, applyPortraits } from '../state/portraitBatch';
import { blend, controls, loss, propose, signature, sliders, type Sliders } from '@shared/referenceGrade';
import { hostPort } from '../ports/host';
import { applyReviewMarks, libraryStore, selectVisiblePaths, showFolder, setFilters, setLibraryOpen, visibleEntries } from '../state/library';
import { canEditPhotoVariants, flushSave, focusForReview, hasPendingEdits, previewLiveGrade, sessionStore, setAdjustments, undoBoundary } from '../state/session';
import { inspect, sheet, source } from './liveImages';
import { sampleControl, type SampleArgs } from './sampleControl';

// All requests have already passed the shared native schema validator.
type Args = Sliders & SampleArgs & {
  portrait?: Portrait;
  autoPortrait?: AutoPortrait;
  paths?: string[]; token?: string; offset?: number; limit?: number;
  folder?: string; findFolder?: string;
  scope?: 'visible' | 'selection'; mode?: 'strict' | 'balanced' | 'loose'; seconds?: number;
  flag?: Flag | 'all'; rating?: Rating; target?: string; view?: 'library' | 'edit';
  size?: number; centerX?: number; centerY?: number;
  personalWeight?: number; strength?: number; references?: string[]; personal?: string[];
};
type Request = { name: string; args: Args; id: string; access: string };
type Marks = Map<string, Pick<CatalogEntry, 'flag' | 'rating'>>;
type Undo = { token: string; run: () => Promise<unknown> };
type Plan = { token: string; apply: (paths?: string[]) => Promise<{ result: object; revert: Undo['run'] | undefined }> };
let plan: Plan | undefined;
let last: Undo | undefined;
let currentAccess: string | undefined;
const library = libraryStore.getState;
const editor = sessionStore.getState;
const uid = () => crypto.randomUUID();

function ensure(ok: unknown, reason = 'Desktop changed. Request a fresh preview.'): asserts ok {
  if (!ok) throw new Error(reason);
}
function ready() {
  ensure(library().ready && !library().busy && !library().importOpen && !editor().batchExporting, 'Desktop is busy');
}
function resolveRows(paths: string[], rows = visibleEntries()) {
  const lookup = new Map(rows.map(e => [e.path, e]));
  ensure(paths.length && new Set(paths).size === paths.length, 'Empty or duplicate selection');
  return paths.map(p => {
    const entry = lookup.get(p);
    ensure(entry, 'Photo is outside current view');
    return entry;
  });
}

function snapshot(a: Args) {
  const l = library(), s = editor(), rows = visibleEntries();
  const offset = a.offset ?? 0;
  return {
    view: l.open ? 'library' : 'edit', filters: l.filters, sort: l.sort, selection: l.selection,
    folders: a.findFolder ? folderGroups(libraryPhotos(l.catalog.entries))
      .filter(f => f.path.toLowerCase().includes(a.findFolder!.toLowerCase())).slice(0, 200) : undefined,
    anchor: l.anchor, total: rows.length, offset, busy: l.busy, exporting: s.batchExporting,
    current: s.selection, ready: !l.open && canEditPhotoVariants(s), saving: s.savingEdits, pendingEdits: hasPendingEdits(),
    conflict: s.externalEditConflict, status: s.status, lastError: s.lastError,
    grade: s.selection ? sliders(s.sidecar.adjustments) : null, film: s.sidecar.params.filmStock,
    portrait: s.selection ? portraitLayers(s.sidecar.adjustments) : [],
    undoToken: last?.token, planToken: plan?.token,
    items: rows.slice(offset, offset + (a.limit ?? 200)).map(({ path, flag, rating, edited, label, capturedAt }) =>
      ({ path, flag, rating, edited, label, capturedAt })),
  };
}

async function focus(a: Args) {
  if (a.view === 'library') {
    ensure(!a.target, 'Use view edit to open a target');
    if (a.folder) ensure(library().catalog.entries.some(e => !e.sample && e.folder === a.folder), 'Unknown library folder');
    if (a.paths) {
      ensure(!a.folder && !a.flag, 'Switch folders or filters before selecting paths');
      resolveRows(a.paths);
    }
    setLibraryOpen(true);
    if (a.folder) showFolder(a.folder);
    if (a.flag) setFilters({ flag: a.flag });
    if (a.paths) selectVisiblePaths(a.paths);
  } else {
    ensure(a.target && !a.flag && !a.folder && !a.paths, 'Choose one visible target');
    const target = a.target;
    const rows = visibleEntries();
    const entry = resolveRows([target], rows)[0]!;
    const { catalog, filters, sort, selection, open } = library();
    const files = rows.map(e => ({ path: e.path, name: e.name, size: e.size, mtime_ms: e.mtimeMs }));
    await focusForReview(entry.folder, files, target, () => {
      ready();
      const now = library();
      ensure(now.catalog === catalog && now.filters === filters && now.sort === sort &&
        now.selection === selection && now.open === open && resolveRows([target])[0] === entry);
    });
    ensure(editor().selection === target, 'Could not open photo');
    selectVisiblePaths([target]);
    setLibraryOpen(false);
  }
  return snapshot({ limit: 1 });
}

async function reviewSources(paths: string[], access: string) {
  const stamps = await invoke<(string | null)[]>('desktop_review_sources', { paths, access });
  ensure(stamps.length === paths.length, 'Could not verify the reviewed photos');
  return new Map(paths.map((path, i) => [path, stamps[i] ?? null]));
}

type Sources = ReadonlyMap<string, string | null>;
async function checkReviewSources(paths: string[], expected: Sources, access: string) {
  const current = await reviewSources(paths, access);
  ensure(paths.every(path => current.get(path) && current.get(path) === expected.get(path)),
    'A reviewed photo changed or is unavailable. Review the photos again.');
}

function reviewScope() {
  const { catalog, filters, selection } = library();
  return { catalog, filters, selection };
}

function checkReviewScope(scope: ReturnType<typeof reviewScope>, cull: boolean) {
  ready();
  const current = library();
  ensure(current.open && current.filters === scope.filters && current.catalog === scope.catalog
    && (!cull || current.selection === scope.selection));
}

function createMarkPlan(sources: Sources, access: string, rows: CatalogEntry[],
  patch: { flag?: Flag; rating?: Rating }, groups: ReturnType<typeof bursts> | false) {
  if (!rows.length) return null;
  const scope = reviewScope();
  const token = uid();
  plan = { token, async apply(paths) {
    checkReviewScope(scope, !!groups);
    ensure(!paths || groups, 'Only a cull plan can be narrowed');
    const chosen = paths ? resolveRows(paths, rows) : rows;
    const targets = chosen.map(e => e.path);
    // A reject decision also depends on the keeper and the rest of its burst.
    const selected = new Set(targets);
    const dependencies = groups ? groups.filter(g => g.reject.some(path => selected.has(path)))
      .flatMap(g => g.members.map(m => m.path)) : targets;
    await checkReviewSources(dependencies, sources, access);
    checkReviewScope(scope, !!groups);
    ensure(resolveRows(targets).every((e, i) => e === chosen[i]));
    const before: Marks = new Map(), after: Marks = new Map();
    for (const e of chosen) {
      before.set(e.path, { flag: e.flag, rating: e.rating });
      after.set(e.path, { flag: patch.flag ?? e.flag, rating: patch.rating ?? e.rating });
    }
    const saved = await applyReviewMarks(after);
    return { result: { changed: after.size, visible: visibleEntries().length }, async revert() {
      await checkReviewSources(targets, sources, access);
      ready();
      const current = new Map(library().catalog.entries.map(e => [e.path, e]));
      ensure(saved.every(e => current.get(e.path) === e), 'A reviewed photo changed after application');
      await applyReviewMarks(before);
      return { restored: before.size };
    } };
  } };
  return token;
}

async function review(a: Args, cull: boolean, access: string) {
  plan = undefined;
  ensure(library().open, 'Open library first');
  const scope = reviewScope();
  const rows = visibleEntries();
  // Resolve only visible paths before asking the desktop for any file metadata.
  const entries = !cull ? resolveRows(a.paths ?? [], rows)
    : a.scope === 'selection' ? resolveRows(scope.selection, rows) : rows;
  ensure(entries.length && entries.length <= 2000, 'Select 1–2000 photos');
  const start = performance.now();
  const sources = await reviewSources(entries.map(e => e.path), access);
  checkReviewScope(scope, cull);
  if (!cull) ensure(entries.every(e => sources.get(e.path)), 'A reviewed photo is unavailable.');
  const markPlan = createMarkPlan.bind(null, sources, access);
  if (!cull) {
    ensure(a.flag !== 'all' && (a.flag || a.rating !== undefined) && a.paths, 'Supply flag or rating');
    const patch = { flag: a.flag, rating: a.rating };
    // Resolve the whole requested scope first, but do not authorize writes
    // or add undo entries for photos that already have the requested marks.
    const changed = resolveRows(a.paths).filter(e =>
      (patch.flag !== undefined && patch.flag !== e.flag) ||
      (patch.rating !== undefined && patch.rating !== e.rating));
    return { count: changed.length, token: markPlan(changed, patch, false) };
  }
  const { items, skipped } = await inspect(entries, sources);
  const groups = bursts(items, a.seconds ?? 15, a.mode ?? 'balanced');
  if (groups.length) await checkReviewSources(groups.flatMap(g => g.members.map(m => m.path)), sources, access);
  checkReviewScope(scope, true);
  const paths = groups.flatMap(g => g.reject);
  return { groups, skipped, total: entries.length, suggested: paths.length,
    token: markPlan(paths.length ? resolveRows(paths, entries) : [], { flag: 'reject' }, groups),
    elapsedMs: Math.round(performance.now() - start) };
}

async function styles(paths: string[]) {
  const values = [];
  for (const path of paths) values.push(signature(await hostPort().thumbnail(path, 512)));
  return values;
}

// Avoid placing an obsolete agent adjustment in the user's undo stack or
// draft. The native save still checks the receipt if a change races this read.
async function checkGradeRevision(frame: ReturnType<typeof editor>, access: string) {
  ensure(frame.selection);
  const { token } = await readEditSnapshot(frame.selection);
  ensure(jsonEqual(token, frame.sidecar.raw._spkRevision), 'Photo changed. Reload it before grading.');
  // Access may have been switched off and back on during the file read.
  await invoke<void>('desktop_check_access', { access });
}

function gradeReady() {
  ready();
  const s = editor();
  ensure(!library().open && canEditPhotoVariants(s) && !s.cropSnapshot && !s.comparing && !s.showingOriginal,
    'Open a single editable photo and wait for the print');
  return s;
}

async function grade(a: Args, access: string) {
  plan = undefined;
  ensure(!a.portrait || !a.autoPortrait, 'Choose manual or automatic portrait lighting');
  if (a.paths) {
    ensure(a.autoPortrait && !a.personal && !a.references && !controls.some(k => a[k] !== undefined)
      && a.strength === undefined && a.personalWeight === undefined, 'Batch accepts autoPortrait and paths only');
    const rows = resolveRows(a.paths);
    const batch = await scanPortraits(rows.map(row => row.path), a.autoPortrait);
    // Measurements can cover more photos than the before/after sheet.
    // Never turn an incomplete preview into a full or silently partial write.
    const shown = batch.rows.slice(0, 6);
    const token = uid();
    let pending: Plan | undefined;
    if (shown.length) pending = { token, async apply(paths) {
      const chosen = paths ? shown.filter(r => paths.includes(r.path)) : shown;
      ensure(chosen.length && chosen.length === (paths?.length ?? batch.rows.length),
        'Request a fresh live_grade. Specify only paths on its contact sheet or preview the remaining photos separately.');
      resolveRows(chosen.map(r => r.path));
      const { undo, ...result } = await applyPortraits(chosen, access);
      return { result, revert: result.changed > 0 ? undo : undefined };
    } };
    const images = [];
    for (const r of shown) {
      for (const url of [r.before, r.after]) {
        const img = new Image();
        img.src = url;
        await img.decode();
        const canvas = document.createElement('canvas');
        canvas.width = img.naturalWidth;
        canvas.height = img.naturalHeight;
        canvas.getContext('2d')!.drawImage(img, 0, 0);
        images.push(canvas);
      }
    }
    const contact = images.length ? sheet(images, undefined, true) : undefined;
    ensure(!shown.length || contact?.contactSheet, 'Could not create the portrait contact sheet');
    const response = { token: pending?.token ?? null, skipped: batch.skipped,
      previews: batch.rows.map(({ path, report }) => ({ path, ...report })),
      ...contact };
    // Do not leave a usable plan if decoding or constructing the sheet fails.
    plan = pending;
    return response;
  }
  const s = gradeReady();
  const base = s.sidecar.adjustments;
  const validate = () => {
    const current = gradeReady();
    ensure(current.selection === s.selection && current.engineSession === s.engineSession && current.sidecar === s.sidecar);
  };
  const hasNudges = controls.some(k => a[k] !== undefined);
  const goal = blend(await styles(a.references ?? []), await styles(a.personal ?? []), (a.personalWeight ?? 50) / 100);
  const lighting = a.autoPortrait ?? a.portrait;
  ensure(goal || hasNudges || lighting, 'Supply references, personal prints, portrait or slider changes');
  validate();
  const before = await previewLiveGrade(base);
  const from = signature(before);
  validate();
  const candidate = async (weight: number) => {
    const next = propose(base, from, goal, weight, a);
    const image = await previewLiveGrade(next);
    validate();
    const look = signature(image);
    return { next, image, error: goal ? loss(look, goal) : null };
  };
  const strength = (a.strength ?? 75) / 100;
  let best: { next: typeof base; image: DisplayImage; error: number | null } =
    goal || hasNudges ? await candidate(strength) : { next: base, image: before, error: null };
  const baseline = goal ? loss(from, goal) : null;
  if (goal && !hasNudges && best.error! >= baseline!) {
    const softer = await candidate(strength / 2);
    if (softer.error! < best.error!) best = softer;
  }
  const portrait = lighting ? await previewPortrait(best.next, best.image, lighting, validate) : undefined;
  if (portrait) best = { next: portrait.next, image: portrait.image, error: goal ? loss(signature(portrait.image), goal) : null };
  const next = best.next;
  const token = uid();
  const unchanged = JSON.stringify(base) === JSON.stringify(next);
  let pending: Plan | undefined;
  if (!unchanged) pending = { token, async apply(paths) {
    ensure(!paths, 'Grade applies to the previewed photo only');
    validate();
    await checkGradeRevision(s, access);
    validate();
    undoBoundary();
    setAdjustments(() => next);
    ensure(editor().sidecar.adjustments === next && await flushSave(), 'Grade not saved. Check the editor.');
    const saved = editor();
    ensure(saved.selection === s.selection && saved.sidecar.adjustments === next);
    return { result: { current: s.selection, grade: sliders(next), portrait: portraitLayers(next) }, async revert() {
      const validateUndo = () => {
        const now = gradeReady();
        ensure(now.selection === saved.selection && now.engineSession === saved.engineSession &&
          now.sidecar === saved.sidecar, 'Photo changed after grading');
      };
      validateUndo();
      await checkGradeRevision(saved, access);
      validateUndo();
      undoBoundary();
      setAdjustments(() => base);
      ensure(await flushSave(), 'Restore not saved');
      return { current: s.selection, grade: sliders(base), portrait: portraitLayers(base) };
    } };
  } };
  const response = { token: pending?.token ?? null, current: s.selection, original: sliders(base), proposed: sliders(next),
    target: goal, errorBefore: baseline, errorAfter: best.error, improved: goal ? best.error! < baseline! : null,
    portrait: portrait?.report, ...sheet([source(before), source(best.image)]) };
  plan = pending;
  return response;
}

async function commit(a: Args) {
  const active = plan;
  ensure(active && active.token === a.token, 'Expired plan');
  plan = undefined;
  const { result, revert } = await active.apply(a.paths);
  // A fully skipped batch did not create a new undoable write.
  if (!revert) return { ...result, undoToken: null };
  last = { token: uid(), run: revert };
  return { ...result, undoToken: last.token };
}

export async function desktopAction(name: string, a: Args, access: string) {
  // The mailbox dispatches one request at a time. A disable/re-enable may
  // happen entirely between polls, including while a preview was rendering.
  ensure(access, 'Missing desktop access revision');
  if (currentAccess !== access) {
    plan = undefined;
    last = undefined;
    currentAccess = access;
  }
  if (name === 'live_state') return snapshot(a);
  if (name === 'live_apply' || name === 'live_undo' || name === 'live_samples' || name === 'live_plan') {
    await invoke<void>('desktop_check_access', { access });
  }
  ready();
  switch (name) {
    case 'live_samples': case 'live_plan': return sampleControl(name, a);
    case 'live_focus': return focus(a);
    case 'live_mark': return review(a, false, access);
    case 'live_cull': return review(a, true, access);
    case 'live_grade': return grade(a, access);
    case 'live_apply': return commit(a);
    case 'live_undo': {
      ensure(last && a.token === last.token, 'Expired undo');
      const result = await last.run();
      last = undefined;
      plan = undefined;
      return result;
    }
    case 'live_sheet': {
      const images = [];
      for (const row of resolveRows(a.paths!)) {
        images.push(source(await hostPort().thumbnail(row.path, a.size ? 1600 : 480)));
      }
      return { paths: a.paths, ...sheet(images, a) };
    }
    default: throw new Error('Unknown desktop command');
  }
}

export function startDesktopControl() {
  async function poll() {
    const request = await invoke<Request | null>('desktop_take');
    if (!request) return;
    const previousPlan = plan;
    const response = await desktopAction(request.name, request.args, request.access)
      .then(result => ({ id: request.id, result }), e => ({ id: request.id, error: String(e) }));
    const replyPlan = plan;
    try {
      await invoke('desktop_reply', { response });
    } catch (error) {
      // A timed-out client may have removed the active request, or its
      // response may not be writable. Require a fresh preview in either case.
      // Keep an earlier delivered plan and the undo receipt of an actual write.
      if (replyPlan !== previousPlan && plan === replyPlan) plan = undefined;
      throw error;
    }
  }
  const tick = () => { void poll().catch(() => undefined).finally(() => window.setTimeout(tick, 250)); };
  tick();
}
