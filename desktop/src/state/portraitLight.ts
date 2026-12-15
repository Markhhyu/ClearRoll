import type { Adjustments } from '@shared/adjustments';
import type { DisplayImage } from '@shared/displayImage';
import { type AutoPortrait, type Portrait, portraitMeter, portraitRecipe, withoutPortrait } from '@shared/portraitLight';
import { t } from '../i18n';
import { legacyProcessVersions, renderProcessVersion } from '@shared/sidecar';
import { detectPortrait } from './detectPortrait';
import { previewLiveGrade, sessionStore } from './session';

export async function previewPortrait(base: Adjustments, print: DisplayImage, options: Portrait | AutoPortrait, validate: () => void,
  render: (a: Adjustments) => Promise<DisplayImage> = previewLiveGrade, linearOverride?: boolean) {
  validate();
  if (!base.enabled) throw new Error(t('portrait.disabled'));
  const s = sessionStore.getState();
  const linear = linearOverride ?? renderProcessVersion(s.sidecar, s.hello?.process_versions ?? legacyProcessVersions) >= 2;
  const clean = withoutPortrait(base);
  const raw = clean === base ? print : await render(clean);
  validate();
  const p: Portrait = 'width' in options ? options : { ...options, ...await detectPortrait(raw) };
  validate();
  const names = [t('portrait.fill'), t('portrait.side'), t('portrait.window')];
  const attempt = async (amount: number) => {
    const { next, meter, layers } = portraitRecipe(clean, raw, { ...p, amount }, names, linear);
    const image = await render(next);
    validate();
    const after = portraitMeter(image, p);
    const excessive = after.clipped > meter.clipped + .003 || after.median - meter.median > .15;
    return { next, image, excessive, report: { face: { x: p.x, y: p.y, width: p.width, automatic: !!p.mesh }, linear, meter, after, layers, amount } };
  };
  try {
    const amount = p.amount ?? 70;
    let result = await attempt(amount);
    if (result.excessive && amount > 1) result = await attempt(Math.max(1, Math.floor(amount * .45)));
    if (result.excessive) throw new Error(t('portrait.bright'));
    return result;
  } catch (e) {
    if (e instanceof Error && (e.message === 'portrait.region' || e.message === 'portrait.full')) {
      throw new Error(t(e.message), { cause: e });
    }
    throw e;
  }
}
