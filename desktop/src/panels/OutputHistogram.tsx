import { HistogramPlot } from '../canvas/HistogramPlot';
import { useHistogram } from '../canvas/output';
import { t } from '../i18n';
import { useSession } from '../state/session';
import { settingsStore, useSettings } from '../state/settings';

export function OutputHistogram() {
  const hasPhoto = useSession((s) => s.selection !== null);
  const visible = useSettings((s) => s.histogramVisible);
  const histogram = useHistogram();
  if (!hasPhoto || (visible && !histogram)) return null;

  const showLabel = t('outputHistogram.showHistogram');
  return (
    <div className="rail-histogram" onKeyDown={(event) => {
      // The focused histogram button handles Enter before the crop shortcut.
      if (event.key === 'Enter') event.stopPropagation();
    }}>
      {visible && histogram ? (
        <HistogramPlot h={histogram} onHide={() => settingsStore.getState().set('histogramVisible', false)} />
      ) : (
        <button
          type="button"
          className="histogram-toggle"
          data-testid="histogram-toggle"
          title={showLabel}
          aria-label={showLabel}
          onClick={() => settingsStore.getState().set('histogramVisible', true)}
        >▤</button>
      )}
    </div>
  );
}
