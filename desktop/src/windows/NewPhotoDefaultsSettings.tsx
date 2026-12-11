import { PillMenu } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { t } from '../i18n';
import { useSession } from '../state/session';
import { settingsStore, useSettings } from '../state/settings';
import { NEW_PHOTO_DEFAULTS, newPhotoStocks } from '@shared/newPhotoDefaults';

export function NewPhotoDefaultsSettings() {
  const catalog = useSession((s) => s.catalog);
  const film = useSettings((s) => s.newPhotoFilmStock);
  const paper = useSettings((s) => s.newPhotoPrintStock);
  const stocks = newPhotoStocks(catalog, { newPhotoFilmStock: film, newPhotoPrintStock: paper });
  const positive = catalog.isPositive(stocks.filmStock);
  const set = settingsStore.getState().set;
  const ready = catalog.films.length > 0;
  return <div className="settings-group" data-testid="new-photo-defaults">
    <div className="settings-heading">
      <h3>{t('newPhotoDefaultsSettings.newPhotographs')}</h3>
      <HelpTip
        text={t('newPhotoDefaultsSettings.usedWhenAPhotographHasNoSaved')}
      />
    </div>
    <PillMenu label={t('newPhotoDefaultsSettings.defaultFilm')} value={stocks.filmStock} disabled={!ready} testId="new-photo-film" scrollable
      options={catalog.filmGroups().flatMap((g) => g.films.map((s) => ({ value: s.id, label: s.name,
        group: g.title === 'Positive' ? t('newPhotoDefaultsSettings.positive') : g.title === 'Negative' ? t('filmGroupNegative') : t('leftRail.blackWhite') })))}
      onChange={(value) => {
        const next = newPhotoStocks(catalog, { newPhotoFilmStock: value, newPhotoPrintStock: stocks.printStock });
        // Change preferences only. Applying these to the active sidecar
        // would replace the open photograph's own stock choices.
        set('newPhotoFilmStock', next.filmStock);
        set('newPhotoPrintStock', next.printStock);
      }} />
    <PillMenu label={t('newPhotoDefaultsSettings.defaultPaper')} value={stocks.printStock} disabled={!ready || positive} testId="new-photo-paper" scrollable
      display={positive ? t('newPhotoDefaultsSettings.directScanNoPaper') : undefined}
      reason={t('newPhotoDefaultsSettings.reversalFilmsAreScannedDirectlyWithoutA')}
      options={catalog.papers.filter((s) => catalog.canPrint(stocks.filmStock, s.id)).map((s) => ({ value: s.id, label: s.name }))}
      onChange={(value) => set('newPhotoPrintStock', value)} />
    <button className="btn" disabled={!ready} onClick={() => {
      set('newPhotoFilmStock', NEW_PHOTO_DEFAULTS.newPhotoFilmStock);
      set('newPhotoPrintStock', NEW_PHOTO_DEFAULTS.newPhotoPrintStock);
    }}>{t('newPhotoDefaultsSettings.restoreStockDefaults')}</button>
  </div>;
}
