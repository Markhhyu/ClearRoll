import { type ReactNode } from 'react';
import { NumberField, PillMenu, ScrubSlider, Section, ToggleRow } from '../../../controls/controls';
import { t } from '../../../i18n';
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
  const heldReason = heldFrame ? t('filmTab.setByFilmEdgeMmSwitchFilm', { label: heldFrame.label, long: heldFrame.long, short: heldFrame.short }) : undefined;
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
        { label: monochrome ? t('filmTab.singleLayerGrainBlackAndWhiteFilm') : t('helpSubLayerGrain'),
          checked: monochrome || e.grainLayered, disabled: !p.grainActive || monochrome, onSelect: () => setE({ grainLayered: !e.grainLayered }) },
      ]}
    >
      <PillMenu
        label={t('sectionFilm')}
        value={p.filmStock}
        scrollable
        options={catalog.filmGroups().flatMap(({ title, films }) => films.map((stock) => ({
          value: stock.id, label: stock.name,
          group: title === 'Positive' ? t('filmGroupPositive') : title === 'Negative' ? t('filmGroupNegative') : t('leftRail.blackWhite'),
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
      <button className="btn" onClick={() => zoomTo(1)}>{t('filmTab.inspectGrainAt100')}</button>
      {decouple && strength(t('filmGrainStrength'), 'grain', p.grainActive)}
      {decouple && (
        <PillMenu
          label={t('filmTab.grainModel')}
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
          label={t('filmTab.fuji4thLayer')}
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
            label={t('filmTab.baseMaterial')}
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
              ? t('filmTab.theSliderStopsAt15The')
              : undefined)}
        </>
      )}
      <ToggleRow label={t('filmGlare')} on={p.glareActive} disabled={!p.printEffects} reason={t('reasonPrintEffectsOff')} onChange={(v) => setParams((q) => ({ ...q, glareActive: v }))} />
      {decouple && (
        <>
          {strength(t('filmGlareStrength'), 'glare', p.glareActive && p.printEffects)}
          <PillMenu
            label={t('filmTab.glareModel')}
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
      title={t('filmTab.development')}
      onReset={() => setD(DEVELOPMENT_DEFAULT)}
      resetHelp={t('filmTab.restoreTheStockDevelopmentSettings')}
    >
      {eligible && (
        <PillMenu
          label={t('filmTab.d7635MmLargeTank')}
          value={minutes}
          options={TRIX_D76_TIMES.map((minutes) => ({
            value: minutes,
            label: minutes === 0 ? t('filmTab.stockProfile')
              : t('filmTab.min20C', { minutes }),
          }))}
          onChange={(trixD76Minutes) => setD({ trixD76Minutes })}
          testId="trix-d76-minutes"
        />
      )}
      <ToggleRow
        disabled={measured}
        reason={t('filmTab.d76UsesTheSelectedTimeAt')}
        label={t('filmTab.pushPull')}
        on={d.active && !measured}
        onChange={(v) => setD({ active: v })}
        testId="development-toggle"
      />
      <ScrubSlider
        label={t('filmTab.pushStops')}
        value={d.pushStops}
        range={[...DEVELOPMENT_PUSH_RANGE] as [number, number]}
        zero={0}
        snap={1 / 3}
        format={(v) => (v > 0 ? '+' : '') + v.toFixed(2)}
        disabled={!d.active || measured}
        reason={measured ? t('filmTab.theMeasuredD76ProcessUsesA')
          : t('filmTab.enablePushPullFirst')}
        onChange={(v) => setD({ pushStops: v })}
        testId="development-push"
      />
      <ScrubSlider
        label={t('filmTab.developerTemperature')}
        value={d.temperatureC}
        range={[...DEVELOPMENT_TEMPERATURE_RANGE] as [number, number]}
        zero={20}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' °C'}
        disabled={!d.active || measured}
        reason={measured ? t('filmTab.theMeasuredD76ProcessUsesA')
          : t('filmTab.enablePushPullFirst')}
        onChange={(v) => setD({ temperatureC: v })}
        testId="development-temperature"
      />
      <ScrubSlider
        label={t('filmTab.grainSeed')}
        sublabel={t('filmTab.0ANewGrainPerRender')}
        value={p.filmSeed}
        range={[0, 9999]}
        snap={1}
        format={(v) => (v < 1 ? t('filmTab.new') : String(Math.round(v)))}
        onChange={(v) => setParams((q) => ({ ...q, filmSeed: Math.round(v) }))}
        testId="grain-seed"
      />
    </Section>
  );
}

function LightingSection() {
  const p = useSession((s) => s.sidecar.params);
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  const stockDefault = t('filmTab.stockDefault');
  const sameAsScan = t('filmTab.sameAsScan');
  const scanOptions = ILLUMINANTS.map((v) => ({ value: v, label: v === '' ? stockDefault : illuminantLabel(v) }));
  const viewOptions = [
    { value: '', label: sameAsScan },
    ...ILLUMINANTS.filter((v) => v !== '').map((v) => ({ value: v, label: illuminantLabel(v) })),
  ];
  return (
    <Section
      id="lighting"
      title={t('filmTab.lighting')}
      onReset={() => set({ scanIlluminant: '', viewingIlluminant: '' })}
      resetHelp={t('filmTab.backToThePrintStockSOwn')}
    >
      <PillMenu
        label={t('filmTab.scanLight')}
        value={p.scanIlluminant}
        options={scanOptions}
        onChange={(v) => set({ scanIlluminant: v })}
        display={p.scanIlluminant === '' ? stockDefault : illuminantLabel(p.scanIlluminant)}
        testId="scan-illuminant"
      />
      <PillMenu
        label={t('filmTab.viewLight')}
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
      title={t('filmTab.printAndScanOptics')}
      help={t('filmTab.judgeEnlargerBlurOnAFullRender')}
      onReset={reset}
      resetHelp={t('helpReset')}
    >
      <ScrubSlider
        label={t('filmTab.densityCurveGamma')}
        value={p.densityCurveGamma}
        range={[...DENSITY_GAMMA_RANGE] as [number, number]}
        zero={1}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ densityCurveGamma: v })}
        testId="density-gamma"
      />
      <ToggleRow label={t('filmTab.blackPointCorrection')} on={p.scannerBlackCorrection} onChange={(v) => set({ scannerBlackCorrection: v })} testId="scanner-black" />
      <ToggleRow label={t('filmTab.whitePointCorrection')} on={p.scannerWhiteCorrection} onChange={(v) => set({ scannerWhiteCorrection: v })} testId="scanner-white" />
      <ScrubSlider
        label={t('filmTab.scannerBlur')}
        value={p.scannerLensBlur}
        range={[...SCANNER_BLUR_RANGE] as [number, number]}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' µm'}
        onChange={(v) => set({ scannerLensBlur: v })}
        testId="scanner-blur"
      />
      <ScrubSlider
        label={t('filmTab.enlargerBlur')}
        value={p.enlargerLensBlur}
        range={[...ENLARGER_BLUR_RANGE] as [number, number]}
        snap={0.1}
        format={(v) => v.toFixed(1) + ' px'}
        onChange={(v) => set({ enlargerLensBlur: v })}
        testId="enlarger-blur"
      />
      <PillMenu
        label={t('filmTab.dichroicHead')}
        value={p.enlargerDichroics}
        options={ENLARGER_DICHROICS.map((v) => ({ value: v, label: enlargerDichroicsLabel(v) }))}
        onChange={(v) => set({ enlargerDichroics: v })}
        display={enlargerDichroicsLabel(p.enlargerDichroics)}
        testId="enlarger-dichroics"
      />
      <PillMenu
        label={t('filmTab.paperSurface')}
        value={p.paperSurface}
        options={PAPER_SURFACES.map((v) => ({ value: v, label: paperSurfaceLabel(v) }))}
        onChange={(v) => set({ paperSurface: v })}
        display={paperSurfaceLabel(p.paperSurface)}
        disabled={!p.printEffects || p.scanFilm || p.digitalIntermediate}
        reason={t('filmTab.availableForOpticalPaperPrintsOnly')}
        testId="paper-surface"
      />
      <ScrubSlider
        label={t('filmTab.printPaperGrain')}
        value={p.printGrainAmount}
        range={[...PRINT_GRAIN_RANGE] as [number, number]}
        zero={0}
        snap={0.1}
        format={(v) => v.toFixed(1)}
        onChange={(v) => set({ printGrainAmount: v })}
        disabled={!p.printEffects || p.scanFilm || p.digitalIntermediate}
        reason={t('filmTab.availableForOpticalPrint2383PrintStock')}
        testId="print-grain-amount"
      />
      <ScrubSlider
        label={t('filmTab.callierQCondenser')}
        value={p.enlargerCallierQ}
        range={[...ENLARGER_CALLIER_Q_RANGE] as [number, number]}
        zero={1}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ enlargerCallierQ: v })}
        disabled={p.scanFilm || p.digitalIntermediate || !monochrome}
        reason={t('filmTab.availableForOpticalBWDarkroomPrints')}
        testId="enlarger-callier-q"
      />
      <PillMenu
        label={t('filmTab.bWSilverTone')}
        value={p.bwSilverTone}
        options={BW_SILVER_TONES.map((v) => ({ value: v, label: bwSilverToneLabel(v) }))}
        onChange={(v) => set({ bwSilverTone: v })}
        display={bwSilverToneLabel(p.bwSilverTone)}
        disabled={p.scanFilm || p.digitalIntermediate || !monochromePaper}
        reason={t('filmTab.availableOnBWSilverPaper')}
        testId="bw-silver-tone"
      />
      <PillMenu
        label={t('filmTab.filmCarrier')}
        value={p.overscanCarrier}
        options={OVERSCAN_CARRIERS.map((v) => ({ value: v, label: carrierLabel(v) }))}
        onChange={(v) => set({ overscanCarrier: v })}
        display={carrierLabel(p.overscanCarrier)}
        disabled={!carrierLive}
        reason={t('filmTab.needsTheFilmEdgeTheCarrierOnly')}
        testId="overscan-carrier"
      />
          <ToggleRow
        label={t('filmTab.halationKeepsHighlightsIntact')}
        sublabel={t('filmTab.offTheHaloAddsLightWithoutDimming')}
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
      title={t('filmTab.labScannerSharpening')}
      onReset={() => set({ scannerModel: 'off', scannerAmount: 1, scanUnsharpSigma: 0.7, scanUnsharpAmount: 0 })}
      resetHelp={t('filmTab.backToDirectOpticalPrintWithNo')}
    >
      <PillMenu<ScannerModel>
        label={t('filmTab.labScanner')}
        value={p.scannerModel}
        options={scannerOptions}
        display={scannerModelLabel(p.scannerModel)}
        disabled={p.digitalIntermediate}
        reason={t('filmTab.digitalIntermediateBypassesPrintScanning')}
        onChange={(v) => set({ scannerModel: v })}
        testId="scanner-model"
      />
      {p.scannerModel !== 'off' && (
        <>
          <ScrubSlider
            label={t('filmTab.scannerIntensity')}
            sublabel={t('filmTab.0DirectOptical100FullBackend')}
            value={p.scannerAmount}
            range={SCANNER_AMOUNT_RANGE}
            snap={0.05}
            format={(v) => `${Math.round(v * 100)}%`}
            disabled={p.digitalIntermediate}
            reason={t('filmTab.digitalIntermediateBypassesPrintScanning')}
            onChange={(v) => set({ scannerAmount: v })}
            testId="scanner-amount"
          />
          <p className="caption">
            {p.scannerModel === 'frontier_sp3000'
              ? t('filmTab.phase1PhysicalModelFrontierSp3000')
              : t('filmTab.phase1PhysicalModelNoritsuHs1800')}
          </p>
        </>
      )}
      <ScrubSlider
        label={t('filmTab.amount')}
        sublabel={t('filmTab.0NoSharpening')}
        value={p.scanUnsharpAmount}
        range={[0, 1.5]}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ scanUnsharpAmount: v })}
        testId="scan-unsharp-amount"
      />
      <ScrubSlider
        label={t('maskRadius')}
        sublabel={t('filmTab.pixelsAtTheFullFrame')}
        value={p.scanUnsharpSigma}
        range={[0, 3]}
        snap={0.1}
        format={(v) => v.toFixed(1)}
        disabled={off}
        reason={t('filmTab.raiseTheAmountFirst')}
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
