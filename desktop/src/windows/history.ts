// history.ts — one line of the history list: what an undo step changed.
//
// The stack stores full snapshots (`UndoEntry` in state/session.ts); a person
// reading the list needs the change between two neighbours. Keep this pure so
// the wording is testable without a store.

import { t, type StringKey } from '../i18n';
import type { LocalAdjustment } from '../shared/localAdjust';
import type { UndoEntry } from '../state/session';

type Snapshot = Pick<UndoEntry, 'noFilm' | 'params' | 'adjustments' | 'geometry' | 'decode' | 'retouch'>;

const PARAM_FIELDS: { key: keyof Snapshot['params']; label: StringKey; unit?: string }[] = [
  { key: 'exposureCompensationEV', label: 'history.exposureCompensation', unit: ' EV' },
  { key: 'printBrightnessStops', label: 'leftRail.printBrightness', unit: ' stops' },
  { key: 'preflashExposure', label: 'history.preflash', unit: ' EV' },
  { key: 'filmFormatMM', label: 'history.filmFormat', unit: ' mm' },
  { key: 'scanFilm', label: 'history.scanFilm' },
  { key: 'digitalIntermediate', label: 'history.digitalIntermediate' },
  { key: 'extendedDynamicRange', label: 'history.extendedDynamicRange' },
  { key: 'printEffects', label: 'history.printEffects' },
  { key: 'grainActive', label: 'filmGrain' },
  { key: 'halationActive', label: 'filmHalation' },
  { key: 'glareActive', label: 'history.glare' },
  { key: 'autoExposure', label: 'history.autoExposure' },
  { key: 'scanIlluminant', label: 'filmTab.scanLight' },
  { key: 'viewingIlluminant', label: 'history.viewingLight' },
];

const ADJUSTMENT_FIELDS: { key: keyof Snapshot['adjustments']; label: StringKey; unit?: string }[] = [
  { key: 'enabled', label: 'history.adjustments' },
  { key: 'temperature', label: 'cameraTemperature' },
  { key: 'tint', label: 'cameraTint' },
  { key: 'exposure', label: 'sectionExposure' },
  { key: 'contrast', label: 'exposureContrast' },
  { key: 'brightness', label: 'exposureBrightness' },
  { key: 'saturation', label: 'exposureSaturation' },
  { key: 'highlights', label: 'maskHighlights' },
  { key: 'shadows', label: 'maskShadows' },
  { key: 'blackPoint', label: 'history.blackPoint' },
  { key: 'whitePoint', label: 'history.whitePoint' },
  { key: 'vignette', label: 'history.vignette' },
];

function changed(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) !== JSON.stringify(b);
}

/** A local layer's own name: a subject mask reads as Background when inverted. */
function localLayerLabel(layer: LocalAdjustment, index: number): string {
  if (layer.kind === 'subject') {
    return `${layer.invert ? t('masksAndFrameTab.background') : t('masksAndFrameTab.subject')} ${index + 1}`;
  }
  const kind = layer.kind === 'radial' ? t('masksAndFrameTab.radial')
    : layer.kind === 'brush' ? t('masksAndFrameTab.brush') : t('masksAndFrameTab.linear');
  return `${kind} ${index + 1}`;
}

/** A short, human line for the step that moved `before` to `after`. */
export function describeChange(before: Snapshot | null, after: Snapshot, stockName: (id: string) => string): string {
  if (!before) return t('history.initialState');
  const p0 = before.params, p1 = after.params;
  if (p0.filmStock !== p1.filmStock) return t('history.film', { value: stockName(p1.filmStock) });
  if (p0.printStock !== p1.printStock) return t('history.paper', { value: stockName(p1.printStock) });
  if ((before.noFilm ?? false) !== (after.noFilm ?? false)) {
    return (after.noFilm ?? false) ? t('history.filmSimulationOff') : t('history.filmSimulationOn');
  }
  const minutes = p1.development.trixD76Minutes ?? 0;
  if ((p0.development.trixD76Minutes ?? 0) !== minutes)
    return minutes ? t('history.d76Min', { minutes }) : t('history.stockDevelopment');
  if (p0.development.active !== p1.development.active) return t('filmTab.development');
  if (p0.development.active) {
    if (p0.development.pushStops !== p1.development.pushStops) {
      const v = p1.development.pushStops;
      return t('history.pushPull', { value: v > 0 ? '+' : '', valueNext: v.toFixed(2) });
    }
    if (p0.development.temperatureC !== p1.development.temperatureC) {
      return t('history.developerC', { value: p1.development.temperatureC.toFixed(1) });
    }
  }
  if (p0.contrastMask.active !== p1.contrastMask.active) return t('history.toneMask');
  if (p0.contrastMask.active) {
    const c0 = p0.contrastMask, c1 = p1.contrastMask;
    if (c0.highlights !== c1.highlights || c0.shadows !== c1.shadows || c0.core !== c1.core || c0.scale !== c1.scale) {
      return t('history.toneMask2', { value: c1.highlights.toFixed(2), valueNext: c1.shadows.toFixed(2) });
    }
  }
  for (const f of PARAM_FIELDS) {
    if (changed(p0[f.key], p1[f.key])) {
      const v = p1[f.key];
      const text = typeof v === 'number' ? `${v.toFixed(v % 1 === 0 ? 0 : 2)}${f.unit ?? ''}` : '';
      return text ? `${t(f.label)} ${text}` : t(f.label);
    }
  }
  for (const f of ADJUSTMENT_FIELDS) {
    const a = before.adjustments[f.key], b = after.adjustments[f.key];
    if (changed(a, b)) {
      if (typeof b === 'number') {
        return `${t(f.label)} ${b > 0 ? '+' : ''}${b.toFixed(2)}`;
      }
      return t(f.label);
    }
  }
  if (changed(before.adjustments.curves, after.adjustments.curves)) return t('sectionCurve');
  if (changed(before.adjustments.colorBalance, after.adjustments.colorBalance)) return t('history.colorBalance');
  const oldLayers = before.adjustments.local ?? [];
  const newLayers = after.adjustments.local ?? [];
  if (changed(oldLayers, newLayers)) {
    const oldById = new Map(oldLayers.map((layer) => [layer.id, layer]));
    const layer = newLayers.find((next) => {
      const old = oldById.get(next.id);
      return !old || changed(old, next);
    });
    // A removal leaves no layer to name; the generic label still beats `Edit`.
    return layer ? localLayerLabel(layer, newLayers.indexOf(layer)) : t('history.localAdjustments');
  }
  if (changed(before.geometry.crop, after.geometry.crop)) return t('sectionCrop');
  if (changed(before.geometry, after.geometry)) return t('history.geometry');
  if (before.decode.whiteBalance !== after.decode.whiteBalance) {
    return t('history.whiteBalance', { whiteBalance: after.decode.whiteBalance });
  }
  if (before.decode.temperature !== after.decode.temperature || before.decode.tint !== after.decode.tint) {
    return t('session.whiteBalance');
  }
  const oldRetouch = before.retouch ?? [];
  const newRetouch = after.retouch ?? [];
  if (changed(oldRetouch, newRetouch)) {
    if (newRetouch.length > oldRetouch.length) {
      const added = newRetouch[newRetouch.length - 1];
      return added?.mode === 'smart'
        ? t('history.smartObjectRemoval')
        : t('history.fastObjectRemoval');
    }
    if (newRetouch.length < oldRetouch.length) {
      return t('history.removeRetouchStep');
    }
    return t('history.objectRemoval');
  }
  return t('history.edit');
}
