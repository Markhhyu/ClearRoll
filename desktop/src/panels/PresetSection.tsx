import { useState } from 'react';
import { BUILTIN_FILM_PRESETS } from '@shared/presets';
import { Section } from '../controls/controls';
import { tz } from '../i18n';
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
    const trimmed = name.trim() || tz(`Preset ${presets.length + 1}`, `预设 ${presets.length + 1}`);
    if (!hasPhoto) return;
    void saveCurrentPreset(trimmed).then((id) => { if (id) setName(''); });
  };

  return (
    <Section id={id} title={tz('Presets', '预设')}>
      <div className="preset-save">
        <input
          className="preset-name-input"
          data-testid="preset-name"
          aria-label={tz('Preset name', '预设名称')}
          value={name}
          placeholder={tz('Preset name', '预设名称')}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') save(); }}
        />
        <button className="btn" data-testid="preset-save" disabled={!hasPhoto} onClick={save}>{tz('Save current', '保存当前')}</button>
      </div>
      {error && <p className="caption caption-error" role="alert">{error}</p>}
      {presets.length === 0 ? (
        <p className="caption">{tz('No presets yet. Save the current settings to reuse them on another photograph.', '还没有预设。把当前设置保存下来，就能套用到其他照片。')}</p>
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
                  title={preset.pack ? `${preset.pack.id} ${preset.pack.version}` : tz('Apply preset', '应用预设')}
                  disabled={!hasPhoto}
                  onClick={() => applyPreset(preset.id)}
                >{preset.name}{preset.pack && <span className="caption"> · {tz('pack', '包')}</span>}</button>
              )}
              {!preset.pack && <>
                <button className="preset-icon" aria-label={tz('Rename', '重命名')} onClick={() => setRenaming({ id: preset.id, name: preset.name })}>✎</button>
                <button className="preset-icon" aria-label={tz('Delete', '删除')} onClick={() => void deletePreset(preset.id)}>✕</button>
              </>}
            </li>
          ))}
        </ul>
      )}
      <div className="preset-group-label">{tz('Curated Film Looks', '精选胶片风格')}</div>
      <ul className="preset-list preset-builtin-list" data-testid="builtin-preset-list">
        {BUILTIN_FILM_PRESETS.map((preset) => (
          <li className="preset-row" key={preset.id}>
            <button
              className="preset-name"
              data-testid="builtin-preset-apply"
              title={tz(preset.descriptionEn, preset.descriptionZh)}
              disabled={!hasPhoto}
              onClick={() => applyBuiltinPreset(preset.id)}
            >{tz(preset.nameEn, preset.nameZh)}</button>
          </li>
        ))}
      </ul>
      <p className="caption">{tz('Applying a preset changes this photograph, not the saved preset.', '应用预设会修改当前照片，不会修改已保存的预设。')}</p>
    </Section>
  );
}
