// gate.ts — why a section is greyed: the host said it cannot do the feature
// (`capabilities.backend.unsupported_features`). Owner's decision for this
// version: the controls are present and disabled, so turning a feature on
// later is wiring, not design.

import { t, type StringKey } from '../i18n';

const FEATURE_NAMES: Record<string, StringKey> = {
  digital_intermediate: 'gate.digitalIntermediate',
  scene_latitude_mapping: 'gate.scenePlacement',
  contrast_mask: 'gate.toneMask',
  overscan: 'gate.filmEdge',
  date_imprint: 'gate.dateBack',
};

export function unsupportedReason(feature: string, supported: boolean): string | null {
  if (supported) return null;
  const key = Object.hasOwn(FEATURE_NAMES, feature) ? FEATURE_NAMES[feature] : undefined;
  const name = key ? t(key) : feature;
  return t('gate.unavailable', { name });
}
