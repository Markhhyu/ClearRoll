// InstantCaptionEditor.tsx -- what a Polaroid's foot says.
//
// The foot used to be fixed (date, film, exposure). This editor makes each
// part a choice: date / film / shutter / aperture / ISO, a date style, or a
// custom line/template. `buildInstantCaption` is the one builder the canvas,
// export and collage share, so editing here changes all of them together.

import {
  INSTANT_DATE_STYLES,
  MAX_CAPTION_BYTES,
  buildInstantCaption,
  instantCaptionBytes,
  instantCaptionFontCss,
  type InstantCaptionOptions,
} from '@shared/instantFrame';
import { PillMenu, ToggleRow } from '../controls/controls';
import { tz } from '../i18n';
import { useSession } from '../state/session';
import { settingsStore, useSettings } from '../state/settings';

export function InstantCaptionEditor({ compact = false, disabled = false, reason, testIdPrefix = '' }: {
  compact?: boolean;
  disabled?: boolean;
  reason?: string;
  /** The tab and the rail both show an editor; keep their test ids apart. */
  testIdPrefix?: string;
}) {
  const id = (name: string) => `${testIdPrefix}${name}`;
  const captionOn = useSettings((s) => s.instantCaption) ?? true;
  const captionText = useSettings((s) => s.instantCaptionText) ?? '';
  const date = useSettings((s) => s.instantCaptionDate) ?? true;
  const film = useSettings((s) => s.instantCaptionFilm) ?? true;
  const shutter = useSettings((s) => s.instantCaptionShutter) ?? true;
  const aperture = useSettings((s) => s.instantCaptionAperture) ?? true;
  const iso = useSettings((s) => s.instantCaptionIso) ?? true;
  const dateStyle = useSettings((s) => s.instantCaptionDateStyle) ?? 'space';
  const metadata = useSession((s) => s.metadata);
  const filmStock = useSession((s) => s.sidecar.params.filmStock);
  const catalog = useSession((s) => s.catalog);
  const options: InstantCaptionOptions = { date, film, shutter, aperture, iso, dateStyle };
  const preview = buildInstantCaption({
    date: metadata?.datetime_original,
    film: catalog?.stock(filmStock)?.name ?? filmStock,
    shutterS: metadata?.shutter_s,
    aperture: metadata?.aperture,
    iso: metadata?.iso,
    custom: captionText,
  }, options);
  const fields = [
    { key: 'instantCaptionDate', label: tz('Date', '日期'), on: date, test: 'date' },
    { key: 'instantCaptionFilm', label: tz('Film', '胶片'), on: film, test: 'film' },
    { key: 'instantCaptionShutter', label: tz('Shutter', '快门'), on: shutter, test: 'shutter' },
    { key: 'instantCaptionAperture', label: tz('Aperture', '光圈'), on: aperture, test: 'aperture' },
    { key: 'instantCaptionIso', label: tz('ISO', 'ISO'), on: iso, test: 'iso' },
  ] as const;

  return (
    <div className={'caption-editor' + (compact ? ' compact' : '')} data-testid={id('instant-caption-editor')}>
      <ToggleRow
        label={tz('Handwritten foot', '底边手写')}
        on={captionOn}
        disabled={disabled}
        reason={reason}
        onChange={(v) => settingsStore.getState().set('instantCaption', v)}
        testId={id('instant-caption-toggle')}
      />
      {captionOn && (
        <>
          <div className="caption-fields" role="group" aria-label={tz('Foot text fields', '底边文字字段')}>
            {fields.map((field) => (
              <button
                key={field.key}
                type="button"
                className={'chip' + (field.on ? ' on' : '')}
                aria-pressed={field.on}
                disabled={disabled}
                title={disabled ? reason : undefined}
                data-testid={id(`instant-caption-${field.test}`)}
                onClick={() => settingsStore.getState().set(field.key, !field.on)}
              >
                {field.label}
              </button>
            ))}
          </div>
          <PillMenu
            label={tz('Date style', '日期格式')}
            value={dateStyle}
            disabled={disabled || (!date && !captionText.includes('{date}'))}
            reason={reason ?? tz('The date field is off.', '日期字段已关闭。')}
            scrollable
            options={INSTANT_DATE_STYLES.map((style) => ({
              value: style.id,
              label: tz(style.label.en, style.label.zh),
            }))}
            onChange={(v) => settingsStore.getState().set('instantCaptionDateStyle', v)}
            testId={id('instant-caption-date-style')}
          />
          <textarea
            className="instant-caption-input"
            data-testid={id('instant-caption-text')}
            rows={compact ? 2 : 3}
            maxLength={200}
            value={captionText}
            disabled={disabled}
            placeholder={tz(
              'Custom line(s) — Chinese supported; max 4 lines / 200 bytes. Blank uses the fields above. Tokens: {date} {film} {shutter} {aperture} {iso}',
              '自定义内容——支持中文；最多 4 行 / 200 字节。留空则使用上面的字段。可用占位符：{date} {film} {shutter} {aperture} {iso}',
            )}
            onChange={(e) => settingsStore.getState().set('instantCaptionText', e.target.value)}
          />
          <div className="caption">
            {tz(
              `${instantCaptionBytes(captionText)} / ${MAX_CAPTION_BYTES} bytes`,
              `${instantCaptionBytes(captionText)} / ${MAX_CAPTION_BYTES} 字节`,
            )}
          </div>
          <div className="caption-preview" data-testid={id('instant-caption-preview')}
            style={{ fontFamily: instantCaptionFontCss(preview) }}>
            {preview || tz('No caption content with the current fields.', '当前字段没有可写的底边内容。')}
          </div>
        </>
      )}
    </div>
  );
}
