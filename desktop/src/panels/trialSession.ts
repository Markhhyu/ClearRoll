import { jsonEqual } from '@shared/params';
import { shouldMapPrintGamut } from '@shared/printGamut';
import type { ViewportROI } from '@shared/protocol';
import type { Sidecar } from '@shared/sidecar';
import type { ExportJob, FrameToExport } from '../export/exporter';
import { prepareSessionForRecipe, type RecipePrepHost } from '../export/recipePrep';
import { t } from '../i18n';
import { hostPort, type TrialPort } from '../ports/host';
import type { SessionState } from '../state/session';

export const SAMPLE_EDGE = 800;

function sameTrialSource(opened: Sidecar, live: Sidecar) {
  if (opened === live) return true;
  // A pending autosave can acknowledge the same draft while the sheet is
  // open. Never copy its old revision back into the editor on Apply.
  if (opened.params !== live.params || opened.raw === live.raw) return false;
  const withoutReceipt = (sc: Sidecar) => ({ ...sc, raw: { ...sc.raw, _spkRevision: undefined } });
  return jsonEqual(withoutReceipt(opened), withoutReceipt(live));
}

export function sameTrialHost(source: SessionState, live: SessionState) {
  // Updating AI settings replaces the editor's hello. A new host handshake
  // replaces the ready state's hello even when it reuses both session IDs.
  if (source.hostState.phase === 'ready') {
    return live.hostState.phase === 'ready' && live.hostState.hello === source.hostState.hello;
  }
  return source.hostState === live.hostState && source.hello === live.hello;
}

export function canInspect(source: SessionState, live: SessionState) {
  return sameTrialHost(source, live) && live.engineSession === source.engineSession && live.selection === source.selection &&
    live.pair === source.pair && live.displaySpace === source.displaySpace && live.catalog === source.catalog &&
    !live.externalEditConflict && !live.retouchBusy && !live.subjectDetecting && !live.batchExporting && !live.exportOpen &&
    !live.developing && !live.redecoding && !live.nativeSizePending && sameTrialSource(source.sidecar, live.sidecar);
}

export function trialPreparation(host: TrialPort = hostPort()): RecipePrepHost {
  // The shared port outlives the process. Scope brush sync to this opening
  // and supply material roots on individual frames, never on the editor.
  return { retouchSync: host.retouchSync?.bind(host) };
}

export function canPreviewRetouch(photo: Pick<Sidecar, 'retouch'>, methods?: readonly string[], host: RecipePrepHost = hostPort()) {
  return !photo.retouch?.some(op => op.enabled) || !!(methods?.includes('retouch_sync') && host.retouchSync);
}

export function trialRenderer(source: SessionState, trialSession: string, preparation: RecipePrepHost,
                              generation: { current: number }, active: () => boolean, setJob: (job: ExportJob | null) => void,
                              host: TrialPort = hostPort()) {
  const { catalog, hello } = source;
  if (!hello) throw Error(t('filmTrials.cancelled'));
  const display = source.displaySpace ?? 'srgb';
  return async (frame: FrameToExport, region?: ViewportROI) => {
    if (!canPreviewRetouch(frame, hello.methods, preparation)) throw Error(t('matrix.retouch'));
    const progressId = 'film-trial-' + crypto.randomUUID();
    setJob({ session: trialSession, progressId });
    try {
      const prepared = await prepareSessionForRecipe(preparation, trialSession, frame, {
        catalog, methods: hello.methods, processVersions: hello.process_versions,
        paramOverrides: { preview_long_edge: SAMPLE_EDGE }, progressId,
        assertCurrent() { if (!active()) throw Error(t('filmTrials.cancelled')); },
      });
      if (!active()) throw Error(t('filmTrials.cancelled'));
      return await host.renderView(trialSession, region ? 'full' : 'live', {
        profile_roots: prepared.profileRoots,
        adjustments: frame.adjustments, geometry: frame.geometry, source_geometry: prepared.sourceGeometry,
        process_version: prepared.processVersion, params: prepared.params,
        ...(shouldMapPrintGamut(hello, display, prepared.processVersion, frame.params, !!frame.pair, frame.noFilm)
          ? { output_gamut: true } : {}),
        display, long_edge: region ? 0 : SAMPLE_EDGE, progress_id: progressId, generation: ++generation.current,
        ...(region ? { viewport_roi: region, format: 'rgba8', cache_display_frame: false } : {}),
      });
    } finally { setJob(null); }
  };
}
