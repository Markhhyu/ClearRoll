import type { Adjustments } from '@shared/adjustments';
import type { DisplayImage } from '@shared/displayImage';
import { canvasGeometryFor, sourceGeometryFor } from '@shared/filmEdge';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { newPhotoSidecar } from '@shared/newPhotoDefaults';
import { isPairPath } from '@shared/pair';
import { type AutoPortrait, portraitLayers } from '@shared/portraitLight';
import { canSaveSidecar, decodeSidecar, encodeSidecar, legacyProcessVersions, renderProcessVersion, type Sidecar } from '@shared/sidecar';
import { decodeWire, isRawPath } from '@shared/whiteBalance';
import { t } from '../i18n';
import { platform } from '../platform';
import { hostPort } from '../ports/host';
import { previewParams } from './displayRecipe';
import { readPreviewSnapshot } from './editSnapshot';
import { indexPortraitEdits } from './library';
import { previewPortrait } from './portraitLight';
import { hasPendingEdits, select, sessionStore } from './session';
import { settingsStore } from './settings';

type Failure = { path: string; reason: string };
type Report = Awaited<ReturnType<typeof previewPortrait>>['report'];
export type PortraitRow = {
  path: string; revision: string; previous: unknown; next: Sidecar;
  report: Omit<Report, 'layers'>; before: string; after: string;
};
export type PortraitBatch = { rows: PortraitRow[]; skipped: Failure[] };
type Restore = Pick<PortraitRow, 'path' | 'revision' | 'previous'>;
const state = () => sessionStore.getState();
const reason = (e: unknown) => e instanceof Error ? e.message : String(e);

async function locked<T>(run: () => Promise<T>, onReleaseError?: (result: T, error: unknown) => void) {
  const s = state();
  if (hasPendingEdits() || s.batchExporting || s.developing || s.redecoding || s.externalEditConflict || s.retouchBusy ||
      s.cropSnapshot || s.exportOpen || s.pair || s.comparing || s.showingOriginal) throw new Error(t('portrait.changed'));
  sessionStore.setState({ batchExporting: true });
  let lease: number | undefined;
  try {
    let outcome: { ok: true; result: T } | { ok: false; error: unknown };
    try {
      lease = await platform().workspaceBegin();
      // A scan or an unrelated batch must never force the current draft to disk.
      const current = state();
      if (hasPendingEdits() || current.selection !== s.selection || current.sidecar !== s.sidecar ||
          current.engineSession !== s.engineSession) throw new Error(t('portrait.changed'));
      outcome = { ok: true, result: await run() };
    } catch (error) {
      outcome = { ok: false, error };
    }
    try {
      if (lease !== undefined) await platform().workspaceEnd(lease);
    } catch (error) {
      // A release failure does not invalidate confirmed row revisions.
      // Scans still fail closed: they have no write receipt to preserve.
      if (outcome.ok) {
        if (!onReleaseError) throw error;
        onReleaseError(outcome.result, error);
      }
    }
    if (!outcome.ok) throw outcome.error;
    return outcome.result;
  } finally {
    sessionStore.setState({ batchExporting: false });
  }
}

function thumb(print: DisplayImage, face: Report['face']) {
  const canvas = document.createElement('canvas');
  // Crop, without resampling, so small faces are legible even in a narrow rail.
  const size = Math.round(Math.min(print.width, print.height) * Math.min(1, face.width * .024));
  const left = Math.max(0, Math.min(print.width - size, Math.round(face.x * print.width / 100 - size / 2)));
  const top = Math.max(0, Math.min(print.height - size, Math.round(face.y * print.height / 100 - size / 2)));
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error(t('portrait.error'));
  ctx.putImageData(new ImageData(new Uint8ClampedArray(print.data), print.width, print.height), -left, -top);
  return canvas.toDataURL('image/png');
}

async function measureFrame(path: string, options: AutoPortrait, validate: () => void): Promise<PortraitRow> {
  const s = state();
  const versions = s.hello?.process_versions ?? legacyProcessVersions;
  if (isPairPath(path)) throw new Error(t('portrait.skipEdited'));
  const { raw: previous, token } = await readPreviewSnapshot(path);
  const sc = previous === null ? newPhotoSidecar(s.catalog, settingsStore.getState()) : decodeSidecar(previous);
  if (!canSaveSidecar(sc, versions) || sc.retouch?.some(op => op.enabled) || sc.placementNeedsFit ||
      portraitLayers(sc.adjustments).length || sc.packs?.film || sc.packs?.print || sc.packs?.lut) {
    throw new Error(t('portrait.skipEdited'));
  }
  const revision = (token as { stamp?: string } | undefined)?.stamp;
  if (!revision) throw new Error(t('portrait.changed'));
  const version = renderProcessVersion(sc, versions);
  const host = hostPort();
  const params = previewParams(s, sc.params, 1280);
  const decode = decodeWire(sc.decode, isRawPath(path));
  const quick = isRawPath(path) && decode ? { ...decode, half_size: true } : decode;
  const { session } = await host.open(path, params, quick, version);
  try {
    validate();
    const render = (adjustments: Adjustments) => host.renderView(session, 'preview', {
      process_version: version, no_film: sc.noFilm, cache_display_frame: false, adjustments,
      geometry: canvasGeometryFor(sc.params, sc.geometry, s.gate, sc.noFilm),
      source_geometry: sourceGeometryFor(sc.params, sc.geometry, s.gate, sc.noFilm) ?? GEOMETRY_DEFAULT,
      display: 'srgb', generation: 0, long_edge: 640, format: 'rgba8',
    });
    const print = await render(sc.adjustments);
    const result = await previewPortrait(sc.adjustments, print, options, validate, render, version >= 2);
    const { face, linear, meter, after, amount } = result.report;
    return {
      path, previous, revision, next: { ...sc, adjustments: result.next },
      report: { face, linear, meter, after, amount }, before: thumb(print, face), after: thumb(result.image, face),
    };
  } finally {
    await host.close(session);
  }
}

export function scanPortraits(paths: string[], options: AutoPortrait, progress?: (done: number) => void, signal?: AbortSignal) {
  return locked(async () => {
    const rows: PortraitRow[] = [], skipped: Failure[] = [];
    const validate = () => { if (signal?.aborted) throw new Error(t('portrait.cancelled')); };
    for (const path of new Set(paths)) {
      validate();
      try { rows.push(await measureFrame(path, options, validate)); }
      catch (e) { skipped.push({ path, reason: reason(e) }); }
      validate();
      progress?.(rows.length + skipped.length);
    }
    return { rows, skipped };
  });
}

// A single workspace lease excludes agent writes. Each file additionally
// checks the revision captured at preview (or at apply for undo).
function writeRows(rows: Restore[], applying: boolean, access?: string) {
  return locked(async () => {
    const swap = platform().portraitSwap;
    if (!swap) throw new Error(t('portrait.error'));
    const changed: Restore[] = [], skipped: Failure[] = [];
    const saved = new Map<string, Sidecar | null>();
    for (const [index, row] of rows.entries()) {
      try {
        const next = applying ? (row as PortraitRow).next : null;
        const value = next ? encodeSidecar(next) : row.previous;
        const revision = await swap(row.path, row.revision, value, access);
        changed.push({ path: row.path, previous: row.previous, revision });
        saved.set(row.path, next ?? (row.previous ? decodeSidecar(row.previous) : null));
      } catch (e) {
        const message = reason(e);
        if (message === 'AGENT_ACCESS_CHANGED') {
          for (const { path } of rows.slice(index)) skipped.push({ path, reason: message });
          break;
        }
        skipped.push({ path: row.path, reason: message });
      }
    }
    const current = state().selection;
    const warnings: string[] = [];
    if (current && saved.has(current)) {
      try { await select(current, { externalReload: true }); } catch (e) { warnings.push(reason(e)); }
    }
    if (saved.size) {
      try { await indexPortraitEdits(saved); } catch (e) { warnings.push(reason(e)); }
    }
    return { changed, skipped, warnings };
  }, (result, error) => {
    result.warnings.push(t('portrait.releaseUnconfirmed', { error: reason(error) }));
  });
}

export async function applyPortraits(rows: PortraitRow[], access?: string) {
  const result = await writeRows(rows, true, access);
  return {
    changed: result.changed.length, skipped: result.skipped, warnings: result.warnings,
    async undo() {
      const restored = await writeRows(result.changed, false, access);
      return { restored: restored.changed.length, skipped: restored.skipped, warnings: restored.warnings };
    },
  };
}
