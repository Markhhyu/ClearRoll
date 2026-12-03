import { useSyncExternalStore } from 'react';
import { useI18n } from '../i18n';
import type { PreviewQueue } from '../state/previewQueue';
import './previewBuildStatus.css';

/** Camera previews are a browsing aid, never the processed film or export. */
export function PreviewBuildStatus({ queue }: { queue: PreviewQueue }) {
  const state = useSyncExternalStore(queue.subscribe, queue.getSnapshot, queue.getSnapshot);
  const { tz } = useI18n();
  if (state.total === 0) return null;
  const finished = !state.current && state.completed + state.failed + state.skipped === state.total;
  const heading = finished
    ? tz('Library thumbnail preparation complete', '图库缩略图准备完成')
    : state.paused
      ? tz('Library thumbnails paused', '图库缩略图已暂停')
      : state.foregroundBusy
        ? tz('Library thumbnails will resume when the engine is idle', '引擎空闲后继续准备图库缩略图')
        : tz('Preparing library thumbnails', '正在准备图库缩略图');
  return (
    <div
      className="preview-build-status"
      data-testid="preview-build-status"
      title={tz('These thumbnails are for browsing; they do not affect the editor image or export.', '这些缩略图只用于浏览，不影响当前照片的编辑画面或导出。')}
    >
      <span className="preview-build-summary" role="status" aria-live="polite">
        {heading} · {tz('Prepared', '已准备')} {state.completed}/{state.total}
        {state.skipped > 0 && ` · ${state.skipped} ${tz('not cached', '张未缓存')}`}
        {state.failed > 0 && ` · ${state.failed} ${tz('could not be generated', '张未能生成')}`}
      </span>
      {!finished && <div className="preview-build-actions">
        <button type="button" onClick={() => queue.setPaused(!state.paused)}>
          {state.paused ? tz('Resume', '继续') : tz('Pause', '暂停')}
        </button>
        <button type="button" onClick={() => queue.cancel()}>{tz('Cancel', '取消')}</button>
      </div>}
    </div>
  );
}
