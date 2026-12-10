import { useState } from 'react';
import { ORIGINAL_VARIANT_ID } from '@shared/sidecar';
import { useI18n } from '../i18n';
import { canEditPhotoVariants, createPhotoVariant, selectPhotoVariant, useSession } from '../state/session';

export function PhotoVersions() {
  const { tz } = useI18n();
  const available = useSession((s) => !!s.selection && !s.pair);
  const canEdit = useSession(canEditPhotoVariants);
  const document = useSession((s) => s.sidecar.document);
  const [name, rename] = useState('');
  if (!available) return null;
  const original = tz('Original', '原配方');

  return (
    <section aria-label={tz('Virtual copies', '虚拟副本')}>
      <label className="row">
        <span className="row-label">{tz('Photo version', '照片版本')}</span>
        <select value={document?.activeVariantId ?? ORIGINAL_VARIANT_ID} disabled={!canEdit}
          onChange={(event) => { void selectPhotoVariant(event.target.value); }}>
          {document ? document.variants.map((variant) => (
            <option key={variant.id} value={variant.id}>{variant.name || original}</option>
          )) : <option value={ORIGINAL_VARIANT_ID}>{original}</option>}
        </select>
      </label>
      <form className="row" onSubmit={(event) => {
        event.preventDefault();
        if (!canEdit || !name.trim()) return;
        createPhotoVariant(name);
        rename('');
      }}>
        <input className="stock-search" type="text" aria-label={tz('Copy name', '副本名称')}
          placeholder={tz('Copy name', '副本名称')} value={name} disabled={!canEdit}
          onChange={(event) => rename(event.target.value)} />
        <button type="submit" className="btn" disabled={!canEdit || !name.trim()}>
          {tz('Create virtual copy', '创建虚拟副本')}
        </button>
      </form>
    </section>
  );
}
