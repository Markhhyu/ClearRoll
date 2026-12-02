// InstantPrintFit.tsx -- the image window a real instant card has.
//
// The card is a physical print, not a responsive frame. If the open photograph
// is 3:2 and the chosen film is Polaroid 600 (79 x 79 mm), an uncropped card is
// a wide card no 600 camera can produce. This row names the mismatch and gives
// one explicit, undoable action: crop to the print.

import { outputSize } from '@shared/geometry';
import { instantFrameFamily, instantTargetRatio } from '@shared/instantFrame';
import { tz } from '../i18n';
import { fitInstantPrint, useSession } from '../state/session';

const ratioText = (ratio: number) =>
  ratio >= 1 ? `${ratio.toFixed(2)}:1` : `1:${(1 / ratio).toFixed(2)}`;

export function InstantPrintFit({ compact = false, testIdPrefix = '' }: {
  compact?: boolean;
  /** The tab and the rail both show this row; keep their test ids apart. */
  testIdPrefix?: string;
}) {
  const id = (name: string) => `${testIdPrefix}${name}`;
  const film = useSession((s) => s.sidecar.params.filmStock);
  const native = useSession((s) => s.nativeSize);
  const geometry = useSession((s) => s.sidecar.geometry);
  const batch = useSession((s) => s.batchExporting);
  const family = instantFrameFamily(film);
  if (!family || !native) return null;
  const out = outputSize(geometry, native);
  const current = out.width / Math.max(1, out.height);
  const target = instantTargetRatio(family, out.width, out.height);
  const mismatch = Math.abs(current - target) / target > 0.01;

  return (
    <div className={'instant-fit' + (compact ? ' compact' : '')} data-testid={id('instant-fit')}>
      <div className="instant-fit-row">
        <span className="instant-fit-title">{tz('Print ratio', '相纸画幅')}</span>
        <span className="caption num" data-testid={id('instant-fit-ratio')}>
          {ratioText(current)} → {ratioText(target)}
        </span>
        <button
          className="btn"
          data-testid={id('instant-fit-crop')}
          disabled={!mismatch || batch}
          title={!native ? undefined : tz('Crop to the image window of this instant card.', '裁切到这款拍立得相纸的像区比例。')}
          onClick={fitInstantPrint}
        >
          {mismatch ? tz('Crop to print', '按拍立得画幅裁切') : tz('Print ratio matched', '画幅已匹配')}
        </button>
      </div>
      <p className="caption" data-testid={id('instant-fit-note')}>
        {mismatch
          ? tz(
            `The current frame is ${ratioText(current)}; this card needs ${ratioText(target)}. Left uncropped, the card would have a shape no real print has.`,
            `当前画面 ${ratioText(current)}，这款相纸应为 ${ratioText(target)}；不裁切会出现真实拍立得没有的卡片形状。`,
          )
          : tz('The frame already fills the print window.', '画面比例已符合这款拍立得相纸。')}
      </p>
    </div>
  );
}
