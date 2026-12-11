import { useSyncExternalStore } from 'react';
import { useI18n } from '../i18n';
import type { PreviewQueue } from '../state/previewQueue';
import './previewBuildStatus.css';

/** Camera previews are a browsing aid, never the processed film or export. */
export function PreviewBuildStatus({ queue }: { queue: PreviewQueue }) {
  const state = useSyncExternalStore(queue.subscribe, queue.getSnapshot, queue.getSnapshot);
  const { t } = useI18n();
  if (state.total === 0) return null;
  const finished = !state.current && state.completed + state.failed + state.skipped === state.total;
  const heading = finished
    ? t('previewBuildStatus.libraryThumbnailPreparationComplete')
    : state.paused
      ? t('previewBuildStatus.libraryThumbnailsPaused')
      : state.foregroundBusy
        ? t('previewBuildStatus.libraryThumbnailsWillResumeWhenTheEngine')
        : t('previewBuildStatus.preparingLibraryThumbnails');
  return (
    <div
      className="preview-build-status"
      data-testid="preview-build-status"
      title={t('previewBuildStatus.theseThumbnailsAreForBrowsingTheyDo')}
    >
      <span className="preview-build-summary" role="status" aria-live="polite">
        {heading} · {t('previewBuildStatus.prepared')} {state.completed}/{state.total}
        {state.skipped > 0 && ` · ${state.skipped} ${t('previewBuildStatus.notCached')}`}
        {state.failed > 0 && ` · ${state.failed} ${t('previewBuildStatus.couldNotBeGenerated')}`}
      </span>
      {!finished && <div className="preview-build-actions">
        <button type="button" onClick={() => queue.setPaused(!state.paused)}>
          {state.paused ? t('previewBuildStatus.resume') : t('previewBuildStatus.pause')}
        </button>
        <button type="button" onClick={() => queue.cancel()}>{t('canvas.cancel')}</button>
      </div>}
    </div>
  );
}
