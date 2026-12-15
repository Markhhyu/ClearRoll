import { packPort } from '../ports/packs';
import { t } from '../i18n';

export async function portraitWeights(part: 'active' | 'detector' | 'landmarker') {
  const read = packPort().portrait;
  if (!read) throw new Error(t('portrait.model'));
  try {
    return new Uint8Array(await read(part));
  } catch (cause) {
    throw new Error(t('portrait.model'), { cause });
  }
}
