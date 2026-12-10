import { type ReactNode } from 'react';
import { NumberField, PillMenu, ScrubSlider, Section, ToggleRow } from '../../../controls/controls';
import { t, tz } from '../../../i18n';
import { selectFilmStock, selectPrintStock, setFilmFrame, setFilmSide, setParams, setSideLengthMM, zoomTo, useSession } from '../../../state/session';
import { settingsStore, useSettings } from '../../../state/settings';
import {
  CONTRAST_MASK_DEFAULT,
  CONTRAST_MASK_SCALE,
  DEVELOPMENT_DEFAULT,
  supportsTriXD76,
  TRIX_D76_TIMES,
  DEVELOPMENT_PUSH_RANGE,
  DEVELOPMENT_TEMPERATURE_RANGE,
  EFFECTS_DEFAULT,
  EFFECT_RANGES,
  FILM_FRAMES,
  FILM_FRAME_CUSTOM,
  ILLUMINANTS,
  illuminantLabel,
  OVERSCAN_CARRIERS,
  carrierLabel,
  ENLARGER_BLUR_RANGE,
  ENLARGER_DICHROICS,
  enlargerDichroicsLabel,
  PAPER_SURFACES,
  paperSurfaceLabel,
  GLARE_MODELS,
  glareModelLabel,
  HALATION_BASE_MATERIALS,
  halationBaseMaterialLabel,
  PRINT_GRAIN_RANGE,
  ENLARGER_CALLIER_Q_RANGE,
  BW_SILVER_TONES,
  bwSilverToneLabel,
  FUJI_FOURTH_LAYER_MODES,
  fujiFourthLayerLabel,
  GRAIN_MODELS,
  grainModelLabel,
  SCANNER_MODELS,
  SCANNER_AMOUNT_RANGE,
  type ScannerModel,
  scannerModelLabel,
  SCANNER_BLUR_RANGE,
  DENSITY_GAMMA_RANGE,
  SIDE_UNIT_DECIMALS,
  SIDE_UNIT_PER_MM,
  type SideUnit,
} from '@shared/params';
import { unsupportedReason } from '../../gate';
import { edgeEffective, edgeFormat } from '@shared/filmEdge';

export function FilmTab() {
  return (
    <>
      <FilmFormatSection />
      <DevelopmentSection />
      <LightingSection />
      <ImagingSection />
      <ScanSection />
      <ToneMaskSection />
    </>
  );
}

function FilmFormatSection() {
  const p = useSession((s) => s.sidecar.params);
  const catalog = useSession((s) => s.catalog);
  const gate = useSession((s) => s.gate);
  const positive = catalog.isPositive(p.filmStock);
  const monochrome = useSession((s) => s.catalog.isMonochrome(s.sidecar.params.filmStock));
  // CineStill 800T: no layer to put back, and the engine reads its own tag whatever the switch says.
  const noLayer = useSession((s) => s.catalog.hasNoAntihalationLayer(s.sidecar.params.filmStock));
  const unit = useSettings((s) => s.sideUnit);
  const decouple = useSettings((s) => s.decoupleEffects);
  const isCustom = p.filmFrame === FILM_FRAME_CUSTOM.id;
  const heldFrame = edgeEffective(p.filmEdge, gate) ? edgeFormat(p.filmEdge.format) : undefined;
  const heldReason = heldFrame ? tz(
    `Set by Film Edge: ${heldFrame.label} (${heldFrame.long} × ${heldFrame.short} mm). Switch Film Edge off to choose a frame here.`,
    `由片边设定：${heldFrame.label}（${heldFrame.long} × ${heldFrame.short} mm）。关闭片边后可在此选择画幅。`,
  ) : undefined;
  const lengthDisabled = !!heldFrame || !isCustom;
  const e = p.effects;
  const setE = (patch: Partial<typeof e>) => setParams((q) => ({ ...q, effects: { ...q.effects, ...patch } }));
  const strength = (label: string, key: 'grain' | 'halation' | 'scatter' | 'couplers' | 'glare', enabled: boolean, sublabel?: ReactNode) => (
    <ScrubSlider label={label} sublabel={sublabel} value={e[key]} range={[...EFFECT_RANGES[key]] as [number, number]} zero={1} snap={0.25} format={(v) => v.toFixed(2)} disabled={!enabled} reason={t('reasonEffectOff')} onChange={(v) => setE({ [key]: v })} />
  );
  return (
    <Section
      id="filmFormat"
      title={t('filmFormat')}
      onReset={() => {
        // The gate overrides the physical frame without replacing its saved
        // controls. An effects reset must leave that held choice intact too.
        if (!heldFrame) {
          setFilmFrame('135');
          setFilmSide('short');
        }
        setParams((q) => ({
          ...q,
          grainActive: true,
          halationActive: true,
          glareActive: true,
          glareModel: 'veiling_psf',
          halationBaseMaterial: 'auto',
          grainModel: 'physical_layers',
          fujiFourthLayer: 'auto',
          effects: EFFECTS_DEFAULT,
        }));
      }}
      resetHelp={t('helpResetFilmFormat')}
      menu={[
        { label: t('helpAllEffectsOn'), onSelect: () => setParams((q) => ({ ...q, grainActive: true, halationActive: true, glareActive: true })) },
        { label: t('helpAllEffectsOff'), onSelect: () => setParams((q) => ({ ...q, grainActive: false, halationActive: false, glareActive: false })) },
        { label: t('helpResetEffectStrengths'), onSelect: () => setParams((q) => ({ ...q, effects: EFFECTS_DEFAULT })) },
        { label: monochrome ? tz('Single-layer grain (black-and-white film)', '单层颗粒（黑白胶片）') : t('helpSubLayerGrain'),
          checked: monochrome || e.grainLayered, disabled: !p.grainActive || monochrome, onSelect: () => setE({ grainLayered: !e.grainLayered }) },
      ]}
    >
      <PillMenu
        label={t('sectionFilm')}
        value={p.filmStock}
        scrollable
        options={catalog.filmGroups().flatMap(({ title, films }) => films.map((stock) => ({
          value: stock.id, label: stock.name,
          group: title === 'Positive' ? t('filmGroupPositive') : title === 'Negative' ? t('filmGroupNegative') : tz('Black & White', '黑白'),
        })))}
        onChange={selectFilmStock}
        testId="darkroom-film-stock"
      />
      <PillMenu
        label={t('sectionPrint')}
        value={p.printStock}
        display={positive || p.scanFilm ? t('printNone') : p.digitalIntermediate ? t('printDigitalIntermediate') : undefined}
        disabled={positive}
        reason={positive ? t('reasonPositiveFilmDisablesPaper') : undefined}
        scrollable
        options={catalog.paperGroups().flatMap(({ title, papers }) => papers.map((stock) => ({
          value: stock.id, label: stock.name,
          group: title === 'Still' ? t('printGroupStill') : t('printGroupCine'),
          disabled: !catalog.canPrint(p.filmStock, stock.id),
        })))}
        onChange={selectPrintStock}
        testId="darkroom-print-stock"
      />
      <PillMenu
        label={t('filmFormatSize')}
        value={p.filmFrame}
        options={FILM_FRAMES.map((f) => ({ value: f.id, label: f.id, badge: f.isCine ? 'CINE' : undefined }))}
        onChange={(v) => setFilmFrame(v)}
        display={heldFrame?.label}
        disabled={!!heldFrame}
        reason={heldReason}
        testId="film-format-size"
      />
      <PillMenu
        label={t('filmFormatSide')}
        value={p.filmSide}
        options={[
          { value: 'short', label: t('filmFormatShort') },
          { value: 'long', label: t('filmFormatLong') },
        ]}
        onChange={(v) => setFilmSide(v)}
        disabled={!!heldFrame}
        reason={heldReason}
        testId="film-format-side"
      />
      <div className={'row' + (lengthDisabled ? ' disabled' : '')} title={heldReason ?? (isCustom ? undefined : t('reasonNonCustomSideLength'))}>
        <span className="row-label">{t('filmFormatSideLength')}</span>
        <NumberField
          value={p.sideLengthMM / SIDE_UNIT_PER_MM[unit]}
          decimals={SIDE_UNIT_DECIMALS[unit]}
          label={t('filmFormatSideLength')}
          onCommit={(v) => setSideLengthMM(v * SIDE_UNIT_PER_MM[unit])}
          disabled={lengthDisabled}
        />
        <PillMenu<SideUnit>
          value={unit}
          options={[
            { value: 'mm', label: 'mm' },
            { value: 'cm', label: 'cm' },
            { value: 'inch', label: 'inch' },
          ]}
          onChange={(v) => settingsStore.getState().set('sideUnit', v)}
          disabled={!!heldFrame}
          reason={heldReason}
          testId="film-format-unit"
        />
      </div>
      <ToggleRow label={t('filmGrain')} on={p.grainActive} onChange={(v) => setParams((q) => ({ ...q, grainActive: v }))} testId="grain-toggle" />
      <button className="btn" onClick={() => zoomTo(1)}>{tz('Inspect grain at 100%', '100% 查看颗粒')}</button>
      {decouple && strength(t('filmGrainStrength'), 'grain', p.grainActive)}
      {decouple && (
        <PillMenu
          label={tz('Grain model', '颗粒模型')}
          value={p.grainModel}
          options={GRAIN_MODELS.map((v) => ({ value: v, label: grainModelLabel(v) }))}
          onChange={(v) => setParams((q) => ({ ...q, grainModel: v }))}
          display={grainModelLabel(p.grainModel)}
          disabled={!p.grainActive}
          reason={t('reasonEffectOff')}
          testId="grain-model"
        />
      )}
      {decouple && !monochrome && (
        <PillMenu
          label={tz('Fuji 4th layer', '富士第四感色层')}
          value={p.fujiFourthLayer}
          options={FUJI_FOURTH_LAYER_MODES.map((v) => ({ value: v, label: fujiFourthLayerLabel(v) }))}
          onChange={(v) => setParams((q) => ({ ...q, fujiFourthLayer: v }))}
          display={fujiFourthLayerLabel(p.fujiFourthLayer)}
          testId="fuji-fourth-layer"
        />
      )}
      <ToggleRow label={t('filmHalation')} on={p.halationActive} onChange={(v) => setParams((q) => ({ ...q, halationActive: v }))} />
      {noLayer ? (
        <ToggleRow label={t('filmAntihalationLayer')} on={false} disabled reason={t('reasonNoAntihalationLayer')} onChange={() => {}} testId="antihalation-toggle" />
      ) : (
        <ToggleRow label={t('filmAntihalationLayer')} on={!e.antihalationRemoved} disabled={!p.halationActive} reason={t('reasonEffectOff')} onChange={(v) => setE({ antihalationRemoved: !v })} testId="antihalation-toggle" />
      )}
      {/* 1.3.4: offered on a film with no anti-halation layer only (the one film whose halo the
          engine draws from it), in both layouts, under the layer it belongs to. */}
      {noLayer && (
        <ScrubSlider label={t('filmHighlightHeadroom')} value={e.highlightHeadroom} range={[...EFFECT_RANGES.highlightHeadroom] as [number, number]} zero={4} snap={0.5} format={(v) => v.toFixed(1)} disabled={!p.halationActive} reason={t('reasonEffectOff')} onChange={(v) => setE({ highlightHeadroom: v })} testId="headroom-slider" />
      )}
      {decouple && (
        <>
          {strength(t('filmHalationStrength'), 'halation', p.halationActive)}
          {strength(t('filmScatterStrength'), 'scatter', p.halationActive)}
          <PillMenu
            label={tz('Base material', '片基材质')}
            value={p.halationBaseMaterial}
            options={HALATION_BASE_MATERIALS.map((v) => ({ value: v, label: halationBaseMaterialLabel(v) }))}
            onChange={(v) => setParams((q) => ({ ...q, halationBaseMaterial: v }))}
            display={halationBaseMaterialLabel(p.halationBaseMaterial)}
            disabled={!p.halationActive}
            reason={t('reasonEffectOff')}
            testId="halation-base-material"
          />
          <ScrubSlider label={t('filmHighlightBoost')} value={e.highlightBoost} range={[0, 8]} snap={0.5} format={(v) => v.toFixed(1)} disabled={!p.halationActive} onChange={(v) => setE({ highlightBoost: v })} />
          <ToggleRow label={t('filmCouplers')} on={e.couplersActive} onChange={(v) => setE({ couplersActive: v })} />
          {strength(t('filmCouplersStrength'), 'couplers', e.couplersActive,
            e.couplers > 1.4
              ? tz('The slider stops at 1.5; the engine accepts up to 1.7, where the monotone guard may trim the applied amount.',
                  '滑块止于 1.5；引擎接受至 1.7，越接近上限越可能被单调守卫压缩实际耦合量。')
              : undefined)}
        </>
      )}
      <ToggleRow label={t('filmGlare')} on={p.glareActive} disabled={!p.printEffects} reason={t('reasonPrintEffectsOff')} onChange={(v) => setParams((q) => ({ ...q, glareActive: v }))} />
      {decouple && (
        <>
          {strength(t('filmGlareStrength'), 'glare', p.glareActive && p.printEffects)}
          <PillMenu
            label={tz('Glare model', '眩光光学模型')}
            value={p.glareModel}
            options={GLARE_MODELS.map((v) => ({ value: v, label: glareModelLabel(v) }))}
            onChange={(v) => setParams((q) => ({ ...q, glareModel: v }))}
            display={glareModelLabel(p.glareModel)}
            disabled={!p.glareActive || !p.printEffects}
            reason={t('reasonPrintEffectsOff')}
            testId="glare-model"
          />
        </>
      )}
    </Section>
  );
}

function DevelopmentSection() {
  const p = useSession((s) => s.sidecar.params);
  const d = p.development;
  const gate = useSession((s) => s.gate);
  const eligible = supportsTriXD76(p, gate);
  const minutes = d.trixD76Minutes ?? 0;
  const measured = eligible && minutes !== 0;
  const setD = (patch: Partial<typeof d>) => setParams((q) => ({ ...q, development: { ...q.development, ...patch } }));
  return (
    <Section
      id="development"
      title={tz('Development', '显影')}
      onReset={() => setD(DEVELOPMENT_DEFAULT)}
      resetHelp={tz('Restore the stock development settings.', '恢复片种默认显影设置。')}
    >
      {eligible && (
        <PillMenu
          label={tz('D-76 · 35 mm, large tank', 'D-76 · 35 mm 大罐')}
          value={minutes}
          options={TRIX_D76_TIMES.map((minutes) => ({
            value: minutes,
            label: minutes === 0 ? tz('Stock profile', '原片种曲线')
              : tz(`${minutes} min · 20 °C`, `${minutes} 分钟 · 20 °C`),
          }))}
          onChange={(trixD76Minutes) => setD({ trixD76Minutes })}
          testId="trix-d76-minutes"
        />
      )}
      <ToggleRow
        disabled={measured}
        reason={tz('D-76 uses the selected time at 20 °C, with agitation every minute.', 'D-76 按所选时间、20 °C、每分钟搅动显影。')}
        label={tz('Push / pull', '推拉显影')}
        on={d.active && !measured}
        onChange={(v) => setD({ active: v })}
        testId="development-toggle"
      />
      <ScrubSlider
        label={tz('Push stops', '推拉档位')}
        value={d.pushStops}
        range={[...DEVELOPMENT_PUSH_RANGE] as [number, number]}
        zero={0}
        snap={1 / 3}
        format={(v) => (v > 0 ? '+' : '') + v.toFixed(2)}
        disabled={!d.active || measured}
        reason={measured ? tz('The measured D-76 process uses a fixed temperature and time.', '原厂 D-76 曲线使用指定温度与时间。')
          : tz('Enable push/pull first.', '请先启用推拉显影。')}
        onChange={(v) => setD({ pushStops: v })}
        testId="development-push"
      />
      <ScrubSlider
        label={tz('Developer temperature', '显影温度')}
        value={d.temperatureC}
        range={[...DEVELOPMENT_TEMPERATURE_RANGE] as [number, number]}
        zero={20}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' °C'}
        disabled={!d.active || measured}
        reason={measured ? tz('The measured D-76 process uses a fixed temperature and time.', '原厂 D-76 曲线使用指定温度与时间。')
          : tz('Enable push/pull first.', '请先启用推拉显影。')}
        onChange={(v) => setD({ temperatureC: v })}
        testId="development-temperature"
      />
      <ScrubSlider
        label={tz('Grain seed', '颗粒种子')}
        sublabel={tz('0 = a new grain per render', '0 = 每次渲染新颗粒')}
        value={p.filmSeed}
        range={[0, 9999]}
        snap={1}
        format={(v) => (v < 1 ? tz('New', '新') : String(Math.round(v)))}
        onChange={(v) => setParams((q) => ({ ...q, filmSeed: Math.round(v) }))}
        testId="grain-seed"
      />
    </Section>
  );
}

function LightingSection() {
  const p = useSession((s) => s.sidecar.params);
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  const stockDefault = tz('Stock default', '片基默认');
  const sameAsScan = tz('Same as scan', '同扫描光源');
  const scanOptions = ILLUMINANTS.map((v) => ({ value: v, label: v === '' ? stockDefault : illuminantLabel(v) }));
  const viewOptions = [
    { value: '', label: sameAsScan },
    ...ILLUMINANTS.filter((v) => v !== '').map((v) => ({ value: v, label: illuminantLabel(v) })),
  ];
  return (
    <Section
      id="lighting"
      title={tz('Lighting', '光源')}
      onReset={() => set({ scanIlluminant: '', viewingIlluminant: '' })}
      resetHelp={tz('Back to the print stock\'s own light.', '恢复为相纸默认光源。')}
    >
      <PillMenu
        label={tz('Scan light', '扫描光源')}
        value={p.scanIlluminant}
        options={scanOptions}
        onChange={(v) => set({ scanIlluminant: v })}
        display={p.scanIlluminant === '' ? stockDefault : illuminantLabel(p.scanIlluminant)}
        testId="scan-illuminant"
      />
      <PillMenu
        label={tz('View light', '观看光源')}
        value={p.viewingIlluminant}
        options={viewOptions}
        onChange={(v) => set({ viewingIlluminant: v })}
        display={p.viewingIlluminant === '' ? sameAsScan : illuminantLabel(p.viewingIlluminant)}
        testId="viewing-illuminant"
      />
    </Section>
  );
}

function ImagingSection() {
  const p = useSession((s) => s.sidecar.params);
  const catalog = useSession((s) => s.catalog);
  const monochrome = catalog.isMonochrome(p.filmStock);
  const monochromePaper = catalog.isMonochrome(p.printStock);
  // The carrier only decides how the border is drawn around an overscanned frame, so
  // with the film edge off it is inert (a 640px render is byte-identical for none and
  // open). Disable it rather than offer a control that does nothing.
  const carrierLive = useSession((s) => edgeEffective(s.sidecar.params.filmEdge, s.gate));
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  const reset = () => set({
    densityCurveGamma: 1,
    scannerWhiteCorrection: false, scannerBlackCorrection: false, scannerLensBlur: 0,
    enlargerLensBlur: 0, enlargerDichroics: 'custom',
    paperSurface: 'off', printGrainAmount: 0, enlargerCallierQ: 1.0, bwSilverTone: 'neutral',
    overscanCarrier: 'none',
  });
  return (
    <Section
      id="imaging"
      title={tz('Print and scan optics', '冲印与扫描光学')}
      help={tz(
        'Judge enlarger blur on a full render or export.',
        '请在整幅渲染或导出时判断放大机模糊。',
      )}
      onReset={reset}
      resetHelp={t('helpReset')}
    >
      <ScrubSlider
        label={tz('Density curve gamma', '密度曲线伽马')}
        value={p.densityCurveGamma}
        range={[...DENSITY_GAMMA_RANGE] as [number, number]}
        zero={1}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ densityCurveGamma: v })}
        testId="density-gamma"
      />
      <ToggleRow label={tz('Black point correction', '黑点校正')} on={p.scannerBlackCorrection} onChange={(v) => set({ scannerBlackCorrection: v })} testId="scanner-black" />
      <ToggleRow label={tz('White point correction', '白点校正')} on={p.scannerWhiteCorrection} onChange={(v) => set({ scannerWhiteCorrection: v })} testId="scanner-white" />
      <ScrubSlider
        label={tz('Scanner blur', '扫描镜头模糊')}
        value={p.scannerLensBlur}
        range={[...SCANNER_BLUR_RANGE] as [number, number]}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' µm'}
        onChange={(v) => set({ scannerLensBlur: v })}
        testId="scanner-blur"
      />
      <ScrubSlider
        label={tz('Enlarger blur', '放大机镜头模糊')}
        value={p.enlargerLensBlur}
        range={[...ENLARGER_BLUR_RANGE] as [number, number]}
        snap={0.1}
        format={(v) => v.toFixed(1) + ' px'}
        onChange={(v) => set({ enlargerLensBlur: v })}
        testId="enlarger-blur"
      />
      <PillMenu
        label={tz('Dichroic head', '分色滤光片')}
        value={p.enlargerDichroics}
        options={ENLARGER_DICHROICS.map((v) => ({ value: v, label: enlargerDichroicsLabel(v) }))}
        onChange={(v) => set({ enlargerDichroics: v })}
        display={enlargerDichroicsLabel(p.enlargerDichroics)}
        testId="enlarger-dichroics"
      />
      <PillMenu
        label={tz('Paper surface', '相纸表面光学')}
        value={p.paperSurface}
        options={PAPER_SURFACES.map((v) => ({ value: v, label: paperSurfaceLabel(v) }))}
        onChange={(v) => set({ paperSurface: v })}
        display={paperSurfaceLabel(p.paperSurface)}
        disabled={!p.printEffects || p.scanFilm || p.digitalIntermediate}
        reason={tz('Available for optical paper prints only.', '仅在实体相纸印放模式下可用。')}
        testId="paper-surface"
      />
      <ScrubSlider
        label={tz('Print paper grain', '相纸 / 2383 微颗粒')}
        value={p.printGrainAmount}
        range={[...PRINT_GRAIN_RANGE] as [number, number]}
        zero={0}
        snap={0.1}
        format={(v) => v.toFixed(1)}
        onChange={(v) => set({ printGrainAmount: v })}
        disabled={!p.printEffects || p.scanFilm || p.digitalIntermediate}
        reason={tz('Available for optical print & 2383 print stock.', '仅在相纸或 2383 印片模式下可用。')}
        testId="print-grain-amount"
      />
      <ScrubSlider
        label={tz('Callier Q (condenser)', '聚光 Callier Q 因子')}
        value={p.enlargerCallierQ}
        range={[...ENLARGER_CALLIER_Q_RANGE] as [number, number]}
        zero={1}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ enlargerCallierQ: v })}
        disabled={p.scanFilm || p.digitalIntermediate || !monochrome}
        reason={tz('Available for optical B&W darkroom prints.', '仅在黑白实体暗房印放模式下可用。')}
        testId="enlarger-callier-q"
      />
      <PillMenu
        label={tz('B&W silver tone', '黑白银盐吸收影调')}
        value={p.bwSilverTone}
        options={BW_SILVER_TONES.map((v) => ({ value: v, label: bwSilverToneLabel(v) }))}
        onChange={(v) => set({ bwSilverTone: v })}
        display={bwSilverToneLabel(p.bwSilverTone)}
        disabled={p.scanFilm || p.digitalIntermediate || !monochromePaper}
        reason={tz('Available on B&W silver paper.', '仅在使用黑白银盐相纸时可用。')}
        testId="bw-silver-tone"
      />
      <PillMenu
        label={tz('Film carrier', '片夹')}
        value={p.overscanCarrier}
        options={OVERSCAN_CARRIERS.map((v) => ({ value: v, label: carrierLabel(v) }))}
        onChange={(v) => set({ overscanCarrier: v })}
        display={carrierLabel(p.overscanCarrier)}
        disabled={!carrierLive}
        reason={tz('Needs the film edge: the carrier only frames an overscanned border.', '需要启用胶片边缘：片夹只决定多出的边框如何呈现。')}
        testId="overscan-carrier"
      />
          <ToggleRow
        label={tz('Halation keeps highlights intact', '光晕保留高光')}
        sublabel={tz('Off: the halo adds light without dimming the source.', '关：光晕只加光，不压暗光源。')}
        on={!p.halationRenormalize}
        onChange={(v) => set({ halationRenormalize: !v })}
        testId="halation-keep-highlights"
      />
</Section>
  );
}

function ScanSection() {
  const p = useSession((s) => s.sidecar.params);
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  const off = p.scanUnsharpAmount <= 0;
  const scannerOptions = SCANNER_MODELS.map((m) => ({ value: m, label: scannerModelLabel(m) }));
  return (
    <Section
      id="scan"
      title={tz('Lab scanner & sharpening', '彩扩扫描与锐化')}
      onReset={() => set({ scannerModel: 'off', scannerAmount: 1, scanUnsharpSigma: 0.7, scanUnsharpAmount: 0 })}
      resetHelp={tz('Back to direct optical print with no sharpening.', '恢复为直出光学扩印、无额外锐化。')}
    >
      <PillMenu<ScannerModel>
        label={tz('Lab scanner', '彩扩扫描仪')}
        value={p.scannerModel}
        options={scannerOptions}
        display={scannerModelLabel(p.scannerModel)}
        disabled={p.digitalIntermediate}
        reason={tz('Digital Intermediate bypasses print scanning.', '数字中间片路径跳过印相扫描。')}
        onChange={(v) => set({ scannerModel: v })}
        testId="scanner-model"
      />
      {p.scannerModel !== 'off' && (
        <>
          <ScrubSlider
            label={tz('Scanner intensity', '扫描仪强度')}
            sublabel={tz('0% = direct optical, 100% = full backend', '0% = 光学直出，100% = 全强度建模')}
            value={p.scannerAmount}
            range={SCANNER_AMOUNT_RANGE}
            snap={0.05}
            format={(v) => `${Math.round(v * 100)}%`}
            disabled={p.digitalIntermediate}
            reason={tz('Digital Intermediate bypasses print scanning.', '数字中间片路径跳过印相扫描。')}
            onChange={(v) => set({ scannerAmount: v })}
            testId="scanner-amount"
          />
          <p className="caption">
            {p.scannerModel === 'frontier_sp3000'
              ? tz(
                  'Phase 1 physical model: Frontier SP-3000 Hyper-Tone latitude, lush greens & grain-cored Hyper-Sharpness.',
                  '第一阶段物理建模：模拟富士 SP-3000 的 Hyper-Tone 宽容度映射、鲜润绿/肤色分离与抑噪 Hyper-Sharpness 锐化。',
                )
              : tz(
                  'Phase 1 physical model: Noritsu HS-1800 narrowband LED separation, open shadows & gentle line-CCD acutance.',
                  '第一阶段物理建模：模拟诺日士 HS-1800 窄带 LED 分色、通透暗部与细腻线阵 CCD 锐度。',
                )}
          </p>
        </>
      )}
      <ScrubSlider
        label={tz('Amount', '强度')}
        sublabel={tz('0 = no sharpening', '0 = 不锐化')}
        value={p.scanUnsharpAmount}
        range={[0, 1.5]}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ scanUnsharpAmount: v })}
        testId="scan-unsharp-amount"
      />
      <ScrubSlider
        label={tz('Radius', '半径')}
        sublabel={tz('pixels at the full frame', '全画幅像素')}
        value={p.scanUnsharpSigma}
        range={[0, 3]}
        snap={0.1}
        format={(v) => v.toFixed(1)}
        disabled={off}
        reason={tz('Raise the amount first.', '先提高强度。')}
        onChange={(v) => set({ scanUnsharpSigma: v })}
        testId="scan-unsharp-sigma"
      />
    </Section>
  );
}

function ToneMaskSection() {
  const p = useSession((s) => s.sidecar.params);
  const gate = useSession((s) => s.gate);
  const reason = unsupportedReason('contrast_mask', gate.contrastMask);
  const m = p.contrastMask;
  const setM = (patch: Partial<typeof m>) => setParams((q) => ({ ...q, contrastMask: { ...q.contrastMask, ...patch } }));
  const printOff = !p.printEffects;
  const disabled = !!reason || printOff;
  const why = printOff ? t('reasonPrintEffectsOff') : (reason ?? undefined);
  const radiusPercent = m.scale * 100;
  return (
    <Section
      id="toneMask"
      title={t('sectionToneMask')}
      help={t('maskCurveCaption')}
      onReset={() => setM(CONTRAST_MASK_DEFAULT)}
      resetHelp={t('helpResetToneMask')}
      unsupported={reason}
    >
      <ToggleRow
        label={t('maskEnable')}
        on={m.active}
        disabled={disabled}
        reason={why}
        onChange={(v) => setM({ active: v })}
        testId="mask-toggle"
      />
      <ScrubSlider
        label={t('maskHighlights')}
        value={m.highlights}
        range={[0, 3]}
        zero={0}
        snap={0.1}
        format={(v) => v.toFixed(2)}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ highlights: v })}
        testId="mask-highlights"
      />
      <ScrubSlider
        label={t('maskShadows')}
        value={m.shadows}
        range={[0, 3]}
        zero={0}
        snap={0.1}
        format={(v) => v.toFixed(2)}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ shadows: v })}
        testId="mask-shadows"
      />
      <ScrubSlider
        label={t('maskCore')}
        value={m.core}
        range={[0, 3]}
        zero={1}
        snap={0.1}
        format={(v) => v.toFixed(2)}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ core: v })}
        testId="mask-core"
      />
      <ScrubSlider
        label={t('maskRadius')}
        value={radiusPercent}
        range={[CONTRAST_MASK_SCALE[0] * 100, CONTRAST_MASK_SCALE[1] * 100]}
        zero={3}
        snap={0.1}
        format={(v) => v.toFixed(1) + ' %'}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ scale: v / 100 })}
        testId="mask-radius"
      />
    </Section>
  );
}
