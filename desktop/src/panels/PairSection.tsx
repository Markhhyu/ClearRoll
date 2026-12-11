import { useState } from 'react';
import { PillMenu, ScrubSlider, Section } from '../controls/controls';
import { isPairPath, pairSpacing, PLACEMENT_DEFAULT, type PairLayer, type PairSide } from '@shared/pair';
import { t } from '../i18n';
import { baseName } from '../platform';
import { click, removePair, setPairHole, setPairLayer, setPairPlacement, swapPairHoles, togglePairPlacing, updatePair, useSession } from '../state/session';

export function PairSection() {
  const pair = useSession((s) => s.pair), layer = useSession((s) => s.pairLayer), info = useSession((s) => s.pairInfo);
  const placing = useSession((s) => s.pairPlacing), frames = useSession((s) => s.frames), batch = useSession((s) => s.batchExporting);
  const [picking, setPicking] = useState<PairSide | null>(null), [filter, setFilter] = useState('');
  if (!pair) return null;
  const side = layer === 'film' ? null : layer, hole = side ? pair[side] : null;
  const title = (l: PairLayer) => l === 'film' ? t('sectionFilm') : l === 'left'
    ? pair.turned ? t('pairSection.topFrame') : t('pairSection.leftFrame')
    : pair.turned ? t('pairSection.bottomFrame') : t('pairSection.rightFrame');
  return <Section id="pair" title={t('pairSection.photoPairHalfFrame')} menu={[{ label: t('pairSection.removeThisPair'), onSelect: () => void removePair(), disabled: batch }]}>
    <p className="caption">{t('pairSection.twoPhotosShareOneFilmFrameAdd')}</p>
    {(['film', 'left', 'right'] as PairLayer[]).map((l) => <button key={l} className={'row pair-layer' + (l === layer ? ' selected' : '')}
      aria-pressed={l === layer} disabled={batch} onClick={() => setPairLayer(l)} data-testid={`pair-layer-${l}`}>
      <span>{title(l)}</span><span className="caption">{l === 'film' ? `${pairSpacing(pair).toFixed(1)} mm` : pair[l]
        ? (info?.[l]?.available === false ? t('pairSection.missing') : '') + baseName(pair[l]!.path) : t('pairSection.empty')}</span>
    </button>)}
    {layer === 'film' ? <>
      <PillMenu label={t('pairSection.camera')} value={pair.turned ? 'turned' : 'level'} disabled={batch}
        options={[{ value: 'level', label: t('pairSection.level') }, { value: 'turned', label: t('pairSection.turned') }]}
        onChange={(v) => updatePair((p) => ({ ...p, turned: v === 'turned' }), { step: true })} />
      <ScrubSlider label={t('pairSection.spacing')} sublabel="mm" value={pairSpacing(pair)} range={[.5, 2]} zero={1} snap={.1}
        disabled={pair.onStrip || batch} reason={t('pairSection.withFilmEdgeTheCameraAdvanceSets')}
        onChange={(v) => updatePair((p) => ({ ...p, spacingMM: v }), { defer: true })} />
      <button className="pill-menu" disabled={batch || (!pair.left && !pair.right)} onClick={swapPairHoles}>{t('pairSection.swapTheTwoFrames')}</button>
      <p className="caption">{t('pairSection.clickAFrameOnTheCanvasTo')}</p>
    </> : hole && side ? <>
      <div className="row"><button className="pill-menu" disabled={batch || info?.[side]?.available === false} onClick={togglePairPlacing}>{placing ? t('leftRail.done') : t('pairSection.cropOnTheCanvas')}</button>
        <button className="pill-menu" disabled={batch} onClick={() => setPairPlacement(side, (p) => ({ ...p, quarterTurns: (p.quarterTurns + 1) % 4 }), false)}>{t('pairSection.turn')}</button></div>
      <ScrubSlider label={t('setScale')} sublabel="×" value={hole.placement.scale} range={[1, 4]} zero={1} snap={.05} disabled={batch} onChange={(v) => setPairPlacement(side, (p) => ({ ...p, scale: v }))} />
      <ScrubSlider label={t('pairSection.across')} value={hole.placement.x} range={[-1, 1]} snap={.05} disabled={batch} onChange={(v) => setPairPlacement(side, (p) => ({ ...p, x: v }))} />
      <ScrubSlider label={t('pairSection.upDown')} value={hole.placement.y} range={[-1, 1]} snap={.05} disabled={batch} onChange={(v) => setPairPlacement(side, (p) => ({ ...p, y: v }))} />
      <div className="row"><button className="pill-menu" disabled={batch} onClick={() => setPicking(side)}>{t('pairSection.replace')}</button>
        <button className="pill-menu" disabled={batch} onClick={() => void setPairHole(side, null)}>{t('setAgentsUninstall')}</button>
        <button className="pill-menu" disabled={batch} onClick={() => setPairPlacement(side, () => ({ ...PLACEMENT_DEFAULT }), false)}>{t('helpResetCrop')}</button></div>
      <button className="pill-menu" disabled={batch || info?.[side]?.available === false} onClick={() => click(hole.path)}>{t('canvas.openFrameAlone')}</button>
      <p className="caption">{info?.[side]?.error ?? t('pairSection.itsExposureAndWhiteBalanceAreIn')}</p>
    </> : side ? <>
      <button className="pill-menu" disabled={batch} onClick={() => setPicking(side)}>{t('pairSection.addFrame')}</button>
      <p className="caption">{t('pairSection.anEmptyHoleIsUnexposedFilmFill')}</p>
    </> : null}
    {picking && <div className="pair-picker" role="dialog" aria-label={t('pairSection.chooseAFrame')}>
      <div className="row"><input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={t('pairSection.filterByName')} /><button className="pill-menu" onClick={() => setPicking(null)}>{t('canvas.cancel')}</button></div>
      {frames.filter((f) => !isPairPath(f.path) && f.name.toLocaleLowerCase().includes(filter.toLocaleLowerCase())).map((f) => <button key={f.path} className="row" onClick={() => { void setPairHole(picking, f.path); setPicking(null); }}>
        {f.name}{pair.left?.path === f.path || pair.right?.path === f.path ? ` · ${t('pairSection.inThisPair')}` : ''}
      </button>)}
    </div>}
  </Section>;
}
