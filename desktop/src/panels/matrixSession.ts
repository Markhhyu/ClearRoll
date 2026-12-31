import { newPhotoSidecar } from '@shared/newPhotoDefaults';
import { isPairPath } from '@shared/pair';
import { fullDelta, jsonEqual } from '@shared/params';
import type { OpenResult, ViewportROI } from '@shared/protocol';
import { decodeSidecar, DEFAULT_PROCESS_VERSION, legacyProcessVersions, renderProcessVersion, type Sidecar } from '@shared/sidecar';
import { decodeWire, isRawPath } from '@shared/whiteBalance';
import { captureExportFrames, type ExportJob } from '../export/exporter';
import { clearPreparedSession, resolveRecipeProfileRoots } from '../export/recipePrep';
import { t } from '../i18n';
import { previewSpace } from '../image/colorSpace';
import { matchTrialLight } from '../image/trialLight';
import { platform } from '../platform';
import { hostPort, type TrialPort, type TrialWorker } from '../ports/host';
import { matchesPreviewRevision, readPreviewSnapshot, type EditSnapshot } from '../state/editSnapshot';
import { flowStore } from '../state/photoFlow';
import { sessionStore } from '../state/session';
import { settingsStore } from '../state/settings';
import { sameStyleRecipe, validStyleSource } from '../state/styleReview';
import { matrixIssue, matrixRecipe, type Column, type Rows, type TrialIssue } from './matrixPlan';
import { matchesTrialGeometry, renderTrialPair, trialPair, type Tiles, type TrialPair, type TrialSample } from './trialDetail';
import { canInspect, canPreviewRetouch, sameTrialHost, SAMPLE_EDGE, trialPreparation, trialRenderer } from './trialSession';

export function matrixRound(paths: Rows) {
  const editor = sessionStore.getState(), pinned = flowStore.getState().source;
  const settings = settingsStore.getState();
  return { paths, editor, pinned, settings, versions: editor.hello?.process_versions ?? legacyProcessVersions,
    worker: null as TrialWorker | null };
}
export type MatrixRound = ReturnType<typeof matrixRound>;

function matrixHost(round: MatrixRound): TrialPort {
  if (round.worker) return round.worker.host;
  // Only the in-page simulator has no native background process.
  if (platform().kind === 'browser') return hostPort();
  throw Error('Missing trial worker');
}

export async function startMatrix(round: MatrixRound, signal: AbortSignal, failed: () => void): Promise<MatrixRound> {
  const begin = hostPort().beginTrial;
  if (!begin && platform().kind === 'browser') return round;
  if (signal.aborted || !begin) throw Error('No trial worker');
  const worker = await begin(signal, failed);
  const hello = worker.hello;
  if (signal.aborted || !hello || hello.backend?.available === false || hello.protocol !== round.editor.hello?.protocol ||
      !['open', 'render_view', 'close', 'cancel'].every(method => hello.methods?.includes(method))) {
    await worker.release();
    throw Error('Trial worker unavailable');
  }
  return { ...round, worker, versions: hello.process_versions ?? legacyProcessVersions };
}

export function matrixCurrent(round: MatrixRound) {
  const live = sessionStore.getState();
  return canInspect(round.editor, live) && live.frames === round.editor.frames && live.gate === round.editor.gate &&
    live.tool === 'select' && !live.softProof.enabled && flowStore.getState().source === round.pinned;
}

interface Document {
  path: string;
  photo: Sidecar;
  receipt: EditSnapshot;
}

export interface MatrixRow {
  path: string;
  document?: Document;
  samples: [TrialSample, TrialSample];
  pair: TrialPair | null;
  light: readonly [number, number] | null;
}

function error(issue: TrialIssue) {
  return { error: t(`matrix.${issue}`) };
}
function failedRow(path: string, issue: TrialIssue): MatrixRow {
  return { path, samples: [error(issue), error(issue)], pair: null, light: null };
}

async function readPhoto(round: MatrixRound, path: string): Promise<Document | TrialIssue> {
  if (isPairPath(path)) return 'unsupported';
  const { editor, pinned, settings, versions } = round;
  try {
    const receipt = structuredClone(await readPreviewSnapshot(path));
    const { raw, token } = receipt;
    if (raw !== null && (typeof raw !== 'object' || Array.isArray(raw))) return 'unreadable';
    if (pinned?.path === path) {
      if (!validStyleSource(pinned, receipt, versions)) return 'changed';
      if (editor.selection === path && !sameStyleRecipe(pinned.recipe, editor.sidecar)) return 'changed';
    }
    if (editor.selection === path && !matchesPreviewRevision(token, editor.sidecar.raw._spkRevision)) return 'changed';
    const photo = path === editor.selection ? editor.sidecar : pinned?.path === path ? pinned.recipe
      : raw === null ? newPhotoSidecar(editor.catalog, settings) : decodeSidecar(raw);
    if (!canPreviewRetouch(photo, (round.worker?.hello ?? editor.hello)?.methods, matrixHost(round))) return 'retouch';
    return matrixIssue(path, photo, editor.catalog, versions, editor.gate) ??
      { path, photo: structuredClone(photo), receipt };
  } catch { return 'unreadable'; }
}

/** Re-read even fresh photos. With no native stamp the browser compares the
 * frozen raw record. No edit receipt is acquired or migrated for a trial. */
export async function matrixUnchanged(round: MatrixRound, rows: readonly MatrixRow[], signal: AbortSignal) {
  // Recheck the style source last, after any slow reads of the targets.
  for (const row of [...rows.slice(1), ...rows.slice(0, 1)]) {
    if (signal.aborted || !matrixCurrent(round)) return false;
    if (!row.document) continue;
    const next = await readPreviewSnapshot(row.path).catch(() => null);
    if (!next || !jsonEqual(row.document.receipt, next)) return false;
  }
  return !signal.aborted && matrixCurrent(round);
}

type Render = ReturnType<typeof trialRenderer>;

/** A single short-lived full-resolution session per row. Reopen on demand
 * for detail rather than retaining three RAW buffers alongside the editor. */
async function withRow<T>(round: MatrixRound, doc: Document, signal: AbortSignal,
                          work: (opened: OpenResult, render: Render, active: () => boolean) => Promise<T>): Promise<T> {
  const { editor, versions } = round, { photo, path } = doc;
  const active = () => !signal.aborted && matrixCurrent(round);
  const sameHost = () => sameTrialHost(editor, sessionStore.getState());
  const host = matrixHost(round), preparation = trialPreparation(host);
  const version = renderProcessVersion(photo, versions);
  let job: ExportJob | null = null;
  let session: string | undefined;
  const cancel = () => {
    if (job && (round.worker || sameHost())) void host.cancel(job.session, job.progressId).catch(() => {});
  };
  signal.addEventListener('abort', cancel, { once: true });
  try {
    if (!active()) throw Error('Expired trial');
    const profileRoots = await resolveRecipeProfileRoots({
      film: photo.packs?.film ?? editor.catalog.stock(photo.params.filmStock)?.pack,
      print: photo.packs?.print ?? editor.catalog.stock(photo.params.printStock)?.pack,
    });
    if (!active()) throw Error('Expired trial');
    job = { session: '', progressId: 'matrix-open-' + crypto.randomUUID() };
    const opened = await host.open(path, { ...fullDelta(photo.params, editor.gate, editor.catalog), preview_long_edge: SAMPLE_EDGE },
      decodeWire(photo.decode, isRawPath(path)), version, job.progressId, { profileRoots });
    job = null;
    if (!opened.session || (!round.worker && opened.session === editor.engineSession)) throw Error('Invalid comparison handle');
    session = opened.session;
    // A legacy PV1 preview may omit native resolution. trialPair separately
    // requires both explicit fields before exposing a 100% inspection.
    if (!active() || (opened.process_version ?? DEFAULT_PROCESS_VERSION) !== version ||
        ![opened.width, opened.height].every(n => Number.isSafeInteger(n) && n > 0 && n <= 65536))
      throw Error('No full-resolution comparison');
    const render = trialRenderer({ ...editor, hello: round.worker?.hello ?? editor.hello },
      session, preparation, { current: 0 }, active, value => { job = value; }, host);
    return await work(opened, render, active);
  } finally {
    signal.removeEventListener('abort', cancel);
    clearPreparedSession(preparation, session);
    if (session && (round.worker || sameHost())) await host.close(session);
  }
}

async function printRow(round: MatrixRound, doc: Document, source: Sidecar, signal: AbortSignal) {
  const { editor, settings } = round;
  return withRow(round, doc, signal, async (opened, render, active) => {
    const sample = async (index: Column): Promise<TrialSample> => {
      const sidecar = matrixRecipe(doc.photo, source, index, editor.catalog);
      if (!sidecar) return error('material');
      try {
        const [item] = await captureExportFrames([doc.path], {
          path: doc.path, session: opened.session, sidecar, native: { width: opened.width, height: opened.height },
          metadata: opened.metadata ?? null,
        }, editor.catalog, editor.gate, settings.recalculateEffectsAfterCrop, () => !active(), settings);
        if (!active() || !item || 'error' in item) return error('render');
        const frame = item.frame;
        if (frame.params.filmStock !== sidecar.params.filmStock || frame.params.printStock !== sidecar.params.printStock ||
            frame.params.scanFilm || frame.scenePlacement ||
            frame.processVersion !== (opened.process_version ?? DEFAULT_PROCESS_VERSION)) return error('unsupported');
        const view = await render(frame);
        if (!active() || view.tier !== 'live' || !view.colorSpace ||
            previewSpace(view.colorSpace) !== (editor.displaySpace ?? 'srgb') ||
            !matchesTrialGeometry(view, frame) || (view.nativeSize &&
              (view.nativeSize.width !== opened.width || view.nativeSize.height !== opened.height)) ||
            view.data.byteLength !== view.width * view.height * (view.format === 'rgba16' ? 8 : 4))
          return error('render');
        return { ...view, frame };
      } catch { return error('render'); }
    };
    const a = await sample(0);
    const b = active() ? await sample(1) : error('changed');
    if (!('error' in a) && !('error' in b) && (a.width !== b.width || a.height !== b.height || a.colorSpace !== b.colorSpace))
      return failedRow(doc.path, 'render');
    const pair = trialPair(round.worker?.hello ?? editor.hello, opened, a, b);
    const light = 'error' in a || 'error' in b ? null : matchTrialLight(a, b);
    return { path: doc.path, document: doc, samples: [a, b], pair, light } satisfies MatrixRow;
  });
}

export async function printMatrix(round: MatrixRound, signal: AbortSignal, progress: (rows: MatrixRow[]) => void) {
  const photos: (Document | TrialIssue)[] = [];
  if (new Set(round.paths.map(path => path.toLowerCase())).size !== 3) return null;
  for (const path of round.paths) {
    if (signal.aborted || !matrixCurrent(round)) return null;
    photos.push(await readPhoto(round, path));
  }
  const source = photos[0]!, rows: MatrixRow[] = [];
  for (const [index, photo] of photos.entries()) {
    if (signal.aborted || !matrixCurrent(round)) return null;
    const path = round.paths[index]!;
    rows.push(typeof photo === 'string' ? failedRow(path, photo)
      : typeof source === 'string' ? failedRow(path, 'source')
      : await printRow(round, photo, source.photo, signal).catch(() => failedRow(path, 'render')));
    if (signal.aborted || !matrixCurrent(round)) return null;
    progress([...rows]);
  }
  return await matrixUnchanged(round, rows, signal) ? rows : null;
}

// There is no trial session to close yet. Let a superseded row leave the
// queue immediately, without cancelling work on the foreground editor.
async function trimEditorScratch(signal: AbortSignal) {
  let stop!: () => void;
  const stopped = new Promise<false>(resolve => { stop = () => resolve(false); });
  signal.addEventListener('abort', stop, { once: true });
  const timer = setTimeout(stop, 5_000);
  try {
    return await Promise.race([stopped, hostPort().trimIdleMemory().then(() => true)]);
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', stop);
  }
}

export async function matrixDetail(round: MatrixRound, row: MatrixRow, region: ViewportROI,
                                   signal: AbortSignal): Promise<Tiles | null> {
  const { document: doc, pair } = row;
  if (!doc || !pair || signal.aborted || !matrixCurrent(round)) return null;
  // The first native pair can overlap the editor's five-second scratch cache.
  // Only the editor owns that pool. Never send its session to the trial worker.
  if (round.worker && round.editor.hello?.methods?.includes('trim_idle_memory')) {
    if (!await trimEditorScratch(signal) || signal.aborted || !matrixCurrent(round)) return null;
  }
  return withRow(round, doc, signal, async (opened, render, active) => {
    if (!opened.full_resolution || opened.width !== pair.source.width || opened.height !== pair.source.height ||
        opened.process_version !== pair.a.processVersion || opened.process_version !== pair.b.processVersion) return null;
    const current = { ...pair, a: { ...pair.a, session: opened.session }, b: { ...pair.b, session: opened.session } };
    const tiles = await renderTrialPair(current, region, render, active);
    return tiles && previewSpace(tiles[0].colorSpace) === (round.editor.displaySpace ?? 'srgb') ? tiles : null;
  });
}
