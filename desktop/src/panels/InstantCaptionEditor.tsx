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
} from '@shared/instantFrame';
import { PillMenu, ToggleRow } from '../controls/controls';
import { t } from '../i18n';
import { setFrameInstant, useFrameInstant, useSession } from '../state/session';

export function InstantCaptionEditor({ compact = false, disabled = false, reason, testIdPrefix = '' }: {
  compact?: boolean;
  disabled?: boolean;
  reason?: string;
  /** The tab and the rail both show an editor; keep their test ids apart. */
  testIdPrefix?: string;
}) {
  const id = (name: string) => `${testIdPrefix}${name}`;
  const { captionEnabled: captionOn, captionText, captionFields } = useFrameInstant();
  const { date, film, shutter, aperture, iso, dateStyle } = captionFields;
  const selection = useSession((s) => s.selection);
  const metadata = useSession((s) => s.metadata);
  const filmStock = useSession((s) => s.sidecar.params.filmStock);
  const catalog = useSession((s) => s.catalog);
  const preview = buildInstantCaption({
    date: metadata?.datetime_original,
    film: catalog?.stock(filmStock)?.name ?? filmStock,
    shutterS: metadata?.shutter_s,
    aperture: metadata?.aperture,
    iso: metadata?.iso,
    custom: captionText,
  }, captionFields);
  const fields = [
    { key: 'date', label: t('dateDate'), on: date },
    { key: 'film', label: t('sectionFilm'), on: film },
    { key: 'shutter', label: t('instantCaptionEditor.shutter'), on: shutter },
    { key: 'aperture', label: t('instantCaptionEditor.aperture'), on: aperture },
    { key: 'iso', label: t('instantCaptionEditor.iso'), on: iso },
  ] as const;
  const unavailable = disabled || !selection;

  return (
    <div className={'caption-editor' + (compact ? ' compact' : '')} data-testid={id('instant-caption-editor')}>
      <ToggleRow
        label={t('instantCaptionEditor.handwrittenFoot')}
        on={captionOn}
        disabled={unavailable}
        reason={reason}
        onChange={(v) => setFrameInstant({ captionEnabled: v }, selection)}
        testId={id('instant-caption-toggle')}
      />
      {captionOn && (
        <>
          <div className="caption-fields" role="group" aria-label={t('instantCaptionEditor.footTextFields')}>
            {fields.map((field) => (
              <button
                key={field.key}
                type="button"
                className={'chip' + (field.on ? ' on' : '')}
                aria-pressed={field.on}
                disabled={unavailable}
                title={unavailable ? reason : undefined}
                data-testid={id(`instant-caption-${field.key}`)}
                onClick={() => setFrameInstant({ captionFields: { [field.key]: !field.on } }, selection)}
              >
                {field.label}
              </button>
            ))}
          </div>
          <PillMenu
            label={t('instantCaptionEditor.dateStyle')}
            value={dateStyle}
            disabled={unavailable || (!date && !captionText.includes('{date}'))}
            reason={reason ?? t('instantCaptionEditor.theDateFieldIsOff')}
            scrollable
            options={INSTANT_DATE_STYLES.map((style) => ({
              value: style.id,
              label: t(style.label),
            }))}
            onChange={(v) => setFrameInstant({ captionFields: { dateStyle: v } }, selection)}
            testId={id('instant-caption-date-style')}
          />
          <textarea
            className="instant-caption-input"
            data-testid={id('instant-caption-text')}
            rows={compact ? 2 : 3}
            maxLength={200}
            value={captionText}
            disabled={unavailable}
            placeholder={t('instantCaptionEditor.customLineSChineseSupportedMax4')}
            onChange={(e) => setFrameInstant({ captionText: e.target.value }, selection)}
          />
          <div className="caption">
            {t('instantCaptionEditor.bytes', { value: instantCaptionBytes(captionText), MAX_CAPTION_BYTES })}
          </div>
          <div className="caption-preview" data-testid={id('instant-caption-preview')}
            style={{ fontFamily: instantCaptionFontCss(preview) }}>
            {preview || t('instantCaptionEditor.noCaptionContentWithTheCurrentFields')}
          </div>
        </>
      )}
    </div>
  );
}
