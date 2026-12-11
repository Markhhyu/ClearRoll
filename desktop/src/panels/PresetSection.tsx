import { useState } from 'react';
import { BUILTIN_FILM_PRESETS } from '@shared/presets';
import { Section } from '../controls/controls';
import { t } from '../i18n';
import { applyBuiltinPreset, applyPreset, deletePreset, renamePreset, saveCurrentPreset, usePresets } from '../state/presets';
import { useSession } from '../state/session';

export function PresetSection({ id = 'presets' }: { id?: string }) {
  const presets = usePresets((s) => s.presets);
  const ready = usePresets((s) => s.ready);
  const error = usePresets((s) => s.error);
  const hasPhoto = useSession((s) => !!s.selection && !s.batchExporting);
  const [name, setName] = useState('');
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);

  if (!ready) return null;
  const save = () => {
    const trimmed = name.trim() || t('presetSection.preset', { value: presets.length + 1 });
    if (!hasPhoto) return;
    void saveCurrentPreset(trimmed).then((id) => { if (id) setName(''); });
  };

  return (
    <Section
      id={id}
      title={t('presetSection.presets')}
      help={t('presetSection.applyingAPresetChangesThisPhotographNot')}
    >
      <div className="preset-save">
        <input
          className="preset-name-input"
          data-testid="preset-name"
          aria-label={t('presetSection.presetName')}
          value={name}
          placeholder={t('presetSection.presetName')}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') save(); }}
        />
        <button className="btn" data-testid="preset-save" disabled={!hasPhoto} onClick={save}>{t('presetSection.saveCurrent')}</button>
      </div>
      {error && <p className="caption caption-error" role="alert">{error}</p>}
      {presets.length === 0 ? (
        <p className="caption">{t('presetSection.noPresetsYet')}</p>
      ) : (
        <ul className="preset-list" data-testid="preset-list">
          {presets.map((preset) => (
            <li className="preset-row" key={preset.id}>
              {renaming?.id === preset.id ? (
                <input
                  className="preset-name-input"
                  autoFocus
                  data-testid="preset-rename"
                  value={renaming.name}
                  onChange={(e) => setRenaming({ id: preset.id, name: e.target.value })}
                  onBlur={() => setRenaming(null)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') { void renamePreset(preset.id, renaming.name); setRenaming(null); }
                    if (e.key === 'Escape') setRenaming(null);
                  }}
                />
              ) : (
                <button
                  className="preset-name"
                  data-testid="preset-apply"
                  title={preset.pack ? `${preset.pack.id} ${preset.pack.version}` : t('presetSection.applyPreset')}
                  disabled={!hasPhoto}
                  onClick={() => applyPreset(preset.id)}
                >{preset.name}{preset.pack && <span className="caption"> · {t('presetSection.pack')}</span>}</button>
              )}
              {!preset.pack && <>
                <button className="preset-icon" aria-label={t('presetSection.rename')} onClick={() => setRenaming({ id: preset.id, name: preset.name })}>✎</button>
                <button className="preset-icon" aria-label={t('presetSection.delete')} onClick={() => void deletePreset(preset.id)}>✕</button>
              </>}
            </li>
          ))}
        </ul>
      )}
      <div className="preset-group-label">{t('presetSection.curatedFilmLooks')}</div>
      <ul className="preset-list preset-builtin-list" data-testid="builtin-preset-list">
        {BUILTIN_FILM_PRESETS.map((preset) => (
          <li className="preset-row" key={preset.id}>
            <button
              className="preset-name"
              data-testid="builtin-preset-apply"
              title={t(preset.description)}
              disabled={!hasPhoto}
              onClick={() => applyBuiltinPreset(preset.id)}
            >{t(preset.name)}</button>
          </li>
        ))}
      </ul>
    </Section>
  );
}
