import { useState } from 'react';
import { ORIGINAL_VARIANT_ID } from '@shared/sidecar';
import { useI18n } from '../i18n';
import { canEditPhotoVariants, createPhotoVariant, savePhotoSnapshot, selectPhotoSnapshot, selectPhotoVariant, useSession } from '../state/session';

export function PhotoVersions() {
  const { t } = useI18n();
  const available = useSession((s) => !!s.selection && !s.pair);
  const canEdit = useSession(canEditPhotoVariants);
  const cropping = useSession(s => !!s.cropSnapshot);
  const canSwitch = canEdit && !cropping;
  const document = useSession((s) => s.sidecar.document);
  const [name, rename] = useState('');
  const [snapshotName, nameSnapshot] = useState('');
  const [pickedSnapshot, pickSnapshot] = useState('');
  if (!available) return null;
  const original = t('photoVersions.original');
  const snapshots = document?.snapshots ?? [];
  const selected = snapshots.find((snapshot) => snapshot.id === pickedSnapshot) ?? snapshots.at(-1);

  return (
    <section aria-label={t('photoVersions.virtualCopies')}>
      <label className="row">
        <span className="row-label">{t('photoVersions.photoVersion')}</span>
        <select value={document?.activeVariantId ?? ORIGINAL_VARIANT_ID} disabled={!canSwitch}
          onChange={(event) => { void selectPhotoVariant(event.target.value); }}>
          {document ? document.variants.map((variant) => (
            <option key={variant.id} value={variant.id}>{variant.name || original}</option>
          )) : <option value={ORIGINAL_VARIANT_ID}>{original}</option>}
        </select>
      </label>
      <form className="row" onSubmit={(event) => {
        event.preventDefault();
        if (!canSwitch || !name.trim()) return;
        createPhotoVariant(name);
        rename('');
      }}>
        <input className="stock-search" type="text" aria-label={t('photoVersions.copyName')}
          placeholder={t('photoVersions.copyName')} value={name} disabled={!canSwitch}
          onChange={(event) => rename(event.target.value)} />
        <button type="submit" className="btn" disabled={!canSwitch || !name.trim()}>
          {t('photoVersions.createVirtualCopy')}
        </button>
      </form>
      <form className="row" onSubmit={(event) => {
        event.preventDefault();
        if (!canEdit || !snapshotName.trim()) return;
        savePhotoSnapshot(snapshotName);
        pickSnapshot('');
        nameSnapshot('');
      }}>
        <input className="stock-search" type="text" aria-label={t('photoVersions.snapshotName')}
          placeholder={t('photoVersions.snapshotName')} value={snapshotName} disabled={!canEdit}
          onChange={(event) => nameSnapshot(event.target.value)} />
        <button type="submit" className="btn" disabled={!canEdit || !snapshotName.trim()}>
          {t('photoVersions.saveSnapshot')}
        </button>
      </form>
      {selected && <div className="row">
        <select aria-label={t('photoVersions.savedSnapshots')} value={selected.id} disabled={!canEdit}
          onChange={(event) => pickSnapshot(event.target.value)}>
          {[...snapshots].reverse().map((snapshot) => (
            <option key={snapshot.id} value={snapshot.id}>{snapshot.name}</option>
          ))}
        </select>
        <button type="button" className="btn" disabled={!canSwitch} onClick={() => { void selectPhotoSnapshot(selected.id); }}>
          {t('photoVersions.restoreSnapshot')}
        </button>
      </div>}
    </section>
  );
}
