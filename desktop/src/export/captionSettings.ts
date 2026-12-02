// captionSettings.ts -- the foot's live choices as one value.
//
// The canvas, export, proof, collage and film trials all freeze the caption at
// a different moment; this helper is what keeps them reading the same fields.

import type { InstantCaptionOptions } from '@shared/instantFrame';
import { settingsStore, type Settings } from '../state/settings';

export interface CaptionSettings extends InstantCaptionOptions {
  enabled: boolean;
  custom: string;
}

export function instantCaptionSettings(settings: Settings = settingsStore.getState()): CaptionSettings {
  return {
    enabled: settings.instantCaption,
    custom: settings.instantCaptionText,
    date: settings.instantCaptionDate,
    film: settings.instantCaptionFilm,
    shutter: settings.instantCaptionShutter,
    aperture: settings.instantCaptionAperture,
    iso: settings.instantCaptionIso,
    dateStyle: settings.instantCaptionDateStyle,
  };
}
