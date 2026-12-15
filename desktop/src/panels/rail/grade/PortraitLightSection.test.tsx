// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT, type Adjustments } from '@shared/adjustments';
import { t } from '../../../i18n';
import { settingsStore } from '../../../state/settings';
import { PortraitLightSection } from './PortraitLightSection';

const hot = vi.hoisted(() => ({
  selection: 'a', engineSession: 's', sidecar: { processVersion: 2, raw: {}, adjustments: {} as Adjustments },
  hello: { process_versions: [1, 2] }, render: vi.fn(), save: vi.fn(), boundary: vi.fn(),
}));
vi.mock('../../../state/session', () => ({
  useSession: (select: (s: typeof hot) => unknown) => select(hot),
  sessionStore: { getState: () => hot }, canEditPhotoVariants: () => true,
  previewLiveGrade: hot.render, setAdjustments: hot.save, undoBoundary: hot.boundary,
}));

let root: Root;
let div: HTMLDivElement;
function image(value: number) {
  return { width: 128, height: 128, data: new Uint8Array(128 * 128 * 4).fill(value), colorSpace: 'srgb' };
}
async function click(text: string) {
  const button = Array.from(div.querySelectorAll('button')).find(b => b.textContent === text);
  expect(button).toBeTruthy();
  await act(async () => button!.click());
}
beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  vi.stubGlobal('ImageData', class {});
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ putImageData: vi.fn() } as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/png;base64,AA==');
  hot.selection = 'a';
  hot.sidecar.adjustments = structuredClone(ADJUSTMENTS_DEFAULT);
  hot.render.mockReset().mockResolvedValue(image(120));
  hot.save.mockClear();
  hot.boundary.mockClear();
  settingsStore.setState({ collapsedSections: {} });
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await act(async () => root.render(<PortraitLightSection />));
});
afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
it('previews at the clicked face without saving and applies in one undo step', async () => {
  expect(hot.render).not.toHaveBeenCalled();
  await click(t('portrait.load'));
  const pick = div.querySelector('img')!.parentElement!;
  vi.spyOn(pick, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 200, 200));
  await act(async () => {
    pick.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1, clientX: 80, clientY: 60 }));
  });
  await click(t('portrait.preview'));
  await click(t('portrait.before'));
  await click(t('portrait.after'));
  expect(hot.save).not.toHaveBeenCalled();
  await click(t('portrait.apply'));
  expect(hot.boundary).toHaveBeenCalledTimes(1);
  expect(hot.save).toHaveBeenCalledTimes(1);
  expect(hot.save.mock.calls[0]![0]().local[0]).toMatchObject({ cx: .4, cy: .3, opacity: .7 });
});
it('rejects applying a preview to a different photo', async () => {
  await click(t('portrait.load'));
  await click(t('portrait.preview'));
  hot.selection = 'b';
  await click(t('portrait.apply'));
  expect(hot.save).not.toHaveBeenCalled();
  expect(div.textContent).toContain(t('portrait.changed'));
});
it('tries a weaker fill on new clipping and blocks a second clipped preview', async () => {
  await click(t('portrait.load'));
  hot.render.mockResolvedValue(image(255));
  await click(t('portrait.preview'));
  expect(hot.render).toHaveBeenCalledTimes(3);
  expect(div.textContent).toContain(t('portrait.bright'));
  expect(div.textContent).not.toContain(t('portrait.apply'));
  expect(hot.save).not.toHaveBeenCalled();
});
