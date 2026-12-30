// TopBar.tsx — the canvas's own bar (`Windows/TopBar.swift`, v4):
// ◧ · import · export · select · crop · [Process] [Original] … status …
// before/after · [zoom %] · zoom out · zoom in · ◨
// Selection is orange, not grey (Capture One's convention).

import { useState } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { BeforeAfter, Crop, Cursor, Export, Import, SidebarLeft, SidebarRight, ZoomIn, ZoomOut } from '../controls/icons';
import { t } from '../i18n';
import { canMakePair, makePair, currentFitZoom, hdrPreviewStatus, measureLinearHighlights, openFolder, pairComplete, relinkPacks, reloadExternalEdits, setOriginal, setPages, setSoftProof, setTool, solveNow, toggleClippingWarnings, toggleCompare, toggleSoftProof, useSession, zoomStep, zoomTo, zoomToFit } from '../state/session';
import { forgetRecentFolders, settingsStore, useSettings } from '../state/settings';
import { openDialog } from './actions';
import { baseName } from '../platform';
import { showModule } from './ModuleBar';
import type { PreviewGamut } from '@shared/displayImage';
import { sourceGeometryFor } from '@shared/filmEdge';
import { useFramePaperStyle, useReplacementBorder } from '../state/borders';
import { packLabel } from '@shared/packRefs';
import { EXPORT_SPACES } from '../export/recipes';
import { useHistogram } from '../canvas/output';
import { histogramStats } from '../canvas/histogram-core';

type MeterReading = Awaited<ReturnType<typeof measureLinearHighlights>>;

function HdrMeter() {
  const [reading, setReading] = useState<MeterReading | 'busy' | 'failed' | null>(null);
  const measure = () => {
    setReading('busy');
    void measureLinearHighlights().then(setReading, () => setReading('failed'));
  };
  return <>
    <DropdownMenu.Item className="menu-item" data-testid="hdr-measure" disabled={reading === 'busy'}
      onSelect={(event) => { event.preventDefault(); measure(); }}>
      {t('topBar.hdrMeasure')}
    </DropdownMenu.Item>
    <div role="status" aria-live="polite" aria-atomic="true">
      {reading === 'busy' && <div className="menu-label">{t('topBar.hdrMeasuring')}</div>}
      {reading === 'failed' && <div className="menu-label">{t('topBar.hdrMeasureFailed')}</div>}
      {reading && typeof reading === 'object' && (
        <div className="menu-label hdr-reading" data-testid="hdr-reading">
          <div>{t('topBar.hdrPeak')} <strong>{reading.peakLinear.toFixed(2)}×</strong></div>
          <div>{t('topBar.hdrAboveWhite')} <strong>{highlightShare(reading)}</strong></div>
          <div>{t('topBar.hdrThreshold')}</div>
        </div>
      )}
    </div>
  </>;
}

function highlightShare({ aboveWhite, pixels }: MeterReading) {
  const percent = 100 * aboveWhite / pixels;
  if (percent > 0 && percent < 0.01) return '<0.01%';
  if (percent < 100 && percent > 99.99) return '>99.99%';
  return percent.toFixed(2) + '%';
}

function HdrStatus({ requested }: { requested: boolean }) {
  const status = useSession(hdrPreviewStatus);
  const frame = useSession((s) => s.imageVersion);
  return <>
    <DropdownMenu.Label id="preview-hdr-status" className="menu-label">
      {requested ? t(`topBar.hdr${status}`) : t('topBar.hdrDisabled')}
    </DropdownMenu.Label>
    {requested && status === 'Active' && <HdrMeter key={frame} />}
  </>;
}

export function TopBar() {
  const leftCollapsed = useSettings((s) => s.leftCollapsed);
  const rightCollapsed = useSettings((s) => s.rightCollapsed);
  const recent = useSettings((s) => s.recentFolders);
  const previewGamut = useSettings((s) => s.previewGamut);
  const hdrRequested = useSettings((s) => s.hdrPreview);
  const hdrActive = useSession((s) => s.hdrPreviewActive);
  const displaySpace = useSession((s) => s.displaySpace);
  const clippingWarnings = useSession((s) => s.clippingWarnings);
  const softProof = useSession((s) => s.softProof);
  const softProofStats = useSession((s) => s.softProofStats);
  const liveHistogram = useHistogram();
  const tool = useSession((s) => s.tool);
  const selection = useSession((s) => s.selection);
  const engine = useSession((s) => s.engineSession);
  const developing = useSession((s) => s.developing);
  const original = useSession((s) => s.showingOriginal);
  const comparing = useSession((s) => s.comparing);
  const filmCanvas = useSession((s) => !!sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, s.sidecar.noFilm));
  const pairPlacing = useSession((s) => s.pairPlacing);
  const exportReady = useSession((s) => pairComplete(s));
  const pairReady = useSession(() => canMakePair());
  const status = useSession((s) => s.status);
  const sidecar = useSession((s) => s.sidecar);
  const catalog = useSession((s) => s.catalog);
  const blockedProfiles = useSession((s) => s.stalePacks);
  const profileReplacements = (['film', 'print'] as const).flatMap((kind) => {
    const pin = sidecar.packs?.[kind];
    const stock = kind === 'film' ? sidecar.params.filmStock : sidecar.params.printStock;
    const active = catalog.stock(stock)?.pack;
    return pin && active?.id === pin.id && active.version !== pin.version &&
      blockedProfiles.some((missing) => missing.id === pin.id && missing.version === pin.version) ? [active] : [];
  });
  const blockedProfileLabel = packLabel(blockedProfiles);
  const border = sidecar.packs?.border;
  const borderStyle = useFramePaperStyle(sidecar.border, border);
  const borderReplacement = useReplacementBorder(sidecar.border, border);
  const savingEdits = useSession((s) => s.savingEdits);
  const lastSavedAt = useSession((s) => s.lastSavedAt);
  const externalConflict = useSession((s) => s.externalEditConflict);
  const view = useSession((s) => s.view);
  const native = useSession((s) => s.nativeSize);
  const hello = useSession((s) => s.hello);
  const zoomLocked = tool === 'crop';
  const fitZoom = useSession((s) => s.fitZoom);
  const pct = Math.round((view.fit ? fitZoom : view.zoom) * 100);
  const displayLabel = displaySpace === 'display-p3' ? 'Display P3' : 'sRGB';
  const softProofSupported = !hello || !!hello.view_options?.includes('export_intent');
  const softProofSpaceLabel = EXPORT_SPACES.find((s) => s.value === softProof.targetColorSpace)?.label ?? softProof.targetColorSpace;
  const fallbackClip = liveHistogram ? (() => {
    const st = histogramStats(liveHistogram);
    return Math.min(1, st.clippedHigh + st.clippedLow);
  })() : null;
  const softProofOutPct = softProofStats
    ? `${(softProofStats.outside_fraction * 100).toFixed(1)}%`
    : null;
  const softProofClipPct = softProofStats
    ? `${(softProofStats.clipped_fraction * 100).toFixed(1)}%`
    : fallbackClip !== null ? `${(fallbackClip * 100).toFixed(1)}%` : null;
  const softProofBadgeText = softProofOutPct !== null && softProofClipPct !== null
    ? t('topBar.softProofOogClip', { softProofSpaceLabel, softProofOutPct, softProofClipPct })
    : softProofClipPct !== null
      ? t('topBar.softProofClip', { softProofSpaceLabel, softProofClipPct })
      : t('topBar.softProof', { softProofSpaceLabel });
  const previewLabel = previewGamut === 'auto' ? `${t('edgeGateAuto')} · ${displayLabel}`
    : previewGamut === 'display-p3' && displaySpace !== 'display-p3' ? 'P3 → sRGB' : displayLabel;
  const previewHelp = t('topBar.previewGamutOnlyInternalWorkingSpaceProphoto');
  const saveLabel = savingEdits ? t('topBar.saving')
    : lastSavedAt ? t('diagnosticSettings.saved') : t('topBar.notSavedYet');
  const info = selection
    ? [baseName(selection), native ? `${native.width}×${native.height}` : '', hello?.mock ? 'mock host' : displayLabel].filter(Boolean).join(' · ')
    : '';
  return (
    <div className="topbar editor-topbar" data-testid="topbar">
      <div className="topbar-controls">
        <div className="topbar-group">
          <button className="icon-btn" title={leftCollapsed ? t('helpDevelopRailShow') : t('helpDevelopRailHide')} onClick={() => settingsStore.getState().set('leftCollapsed', !leftCollapsed)}>
            <SidebarLeft />
          </button>
          <button className="icon-btn" title={t('helpOpen') + ' (Ctrl+O)'} onClick={() => void openDialog()} data-testid="open-button">
            <Import />
          </button>
          <button className="pill-menu library-entry" title={t('topBar.libraryCtrlShiftL')} onClick={() => showModule('library')} data-testid="library-button">
            <span aria-hidden="true">▦</span>
            <span>{t('topBar.library')}</span>
          </button>
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button className="icon-btn dim recent-button" title={t('topBar.openRecent')} aria-label={t('topBar.openRecent')} data-testid="recent-button">▾</button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu" sideOffset={4} align="start" data-testid="recent-menu">
                {recent.length === 0 && <div className="menu-label">{t('topBar.noRecentFolders')}</div>}
                {recent.map((dir) => (
                  <DropdownMenu.Item key={dir} className="menu-item" title={dir} onSelect={() => void openFolder(dir)}>
                    {baseName(dir) || dir}
                  </DropdownMenu.Item>
                ))}
                {recent.length > 0 && <>
                  <div className="menu-sep" />
                  <DropdownMenu.Item className="menu-item" onSelect={forgetRecentFolders}>{t('topBar.clearMenu')}</DropdownMenu.Item>
                </>}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
          <button className="icon-btn" title={t('helpExport') + ' (Ctrl+E)'} disabled={!selection || !exportReady} onClick={() => setPages({ exportOpen: true })} data-testid="export-button">
            <Export />
          </button>
        </div>
        <div className="topbar-group">
          <button className="pill-menu" disabled={!pairReady} onClick={() => void makePair()} title={t('topBar.combinePhotosIntoAHalfFramePair')} data-testid="make-pair">{t('topBar.pairPhotos')}</button>
          <button className={'icon-btn ' + (tool === 'select' ? 'active' : 'dim')} title={t('helpSelect') + ' (V)'} onClick={() => setTool('select')}>
            <Cursor />
          </button>
          <button className={'icon-btn ' + (tool === 'crop' || pairPlacing ? 'active' : 'dim')} title={t('topBar.cropC')} onClick={() => setTool(tool === 'crop' ? 'select' : 'crop')} data-testid="crop-tool">
            <Crop />
          </button>
        </div>
        <div className="topbar-group topbar-process-group">
          <button
            className={'action-pill' + (engine && !developing && !blockedProfiles.length ? ' active' : '')}
            disabled={!engine || developing || !!blockedProfiles.length}
            onClick={() => void solveNow()}
            title={blockedProfileLabel
              ? t('topBar.installContentPackToDevelopThisFrame', { blockedProfileLabel })
              : t('topBar.autoExposureAndTheEnlargerFilterPack')}
            data-testid="process"
          >
            {t('actionSolve')}
          </button>
          <button className={'action-pill' + (original ? ' active' : '')} disabled={!selection || filmCanvas} onClick={() => setOriginal(!original)} title={filmCanvas ? t('topBar.useFramingToViewTheSourceWith') : t('topBar.showTheCurrentDecodeBeforeFilmSimulation')}>
            {t('actionOriginal')}
          </button>
        </div>
        <div className="topbar-group topbar-display-group">
          <button type="button" className={'action-pill' + (clippingWarnings ? ' active' : '')} disabled={!selection}
            aria-pressed={clippingWarnings} onClick={toggleClippingWarnings} data-testid="clipping-warnings"
            title={t('topBar.clippingWarningsJRedForHighlightsBlue')}>
            {t('topBar.clipping')}
          </button>
          <button
            className={'zoom-pill soft-proof-toggle' + (softProof.enabled ? ' active' : '')}
            disabled={!selection || !softProofSupported}
            aria-pressed={softProof.enabled}
            onClick={toggleSoftProof}
            title={t('topBar.softProofTargetExportColorSpaceOn')}
            data-testid="soft-proof-toggle"
          >
            {t('topBar.proof')}
          </button>
          {softProof.enabled && (
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  className="zoom-pill soft-proof-space"
                  disabled={!selection || !softProofSupported}
                  aria-label={t('topBar.softProofTargetColorSpace')}
                  title={t('topBar.chooseTargetColorSpaceForSoftProofing')}
                  data-testid="soft-proof-space"
                >
                  {softProofSpaceLabel}
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content className="menu" sideOffset={4} data-testid="soft-proof-space-menu">
                  {EXPORT_SPACES.map((space) => (
                    <DropdownMenu.Item
                      key={space.value}
                      className="menu-item"
                      data-testid={`soft-proof-space-${space.value}`}
                      onSelect={() => setSoftProof({ enabled: true, targetColorSpace: space.value })}
                    >
                      <span className="check">{softProof.targetColorSpace === space.value ? '✓' : ''}</span>
                      {space.label}
                    </DropdownMenu.Item>
                  ))}
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          )}
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button className="zoom-pill" title={previewHelp}
                aria-label={hdrActive ? t('topBar.previewGamut') + ' · HDR' : t('topBar.previewGamut')}
                data-testid="preview-gamut">{hdrActive ? 'HDR · ' + displayLabel : previewLabel}</button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu" sideOffset={4}>
                {(['auto', 'srgb', 'display-p3'] as PreviewGamut[]).map((gamut) => (
                  <DropdownMenu.Item key={gamut} className="menu-item" onSelect={() => settingsStore.getState().set('previewGamut', gamut)}>
                    <span className="check">{previewGamut === gamut ? '✓' : ''}</span>
                    {gamut === 'auto' ? t('topBar.automatic') : gamut === 'srgb' ? 'sRGB' : 'Display P3'}
                  </DropdownMenu.Item>
                ))}
                {import.meta.env.VITE_CLEARROLL_HDR_PREVIEW === '1' && <>
                  <DropdownMenu.Separator className="menu-sep" />
                  <DropdownMenu.CheckboxItem className="menu-item" data-testid="preview-hdr"
                    checked={hdrRequested} aria-describedby="preview-hdr-status"
                    onCheckedChange={(checked) => settingsStore.getState().set('hdrPreview', checked)}>
                    <DropdownMenu.ItemIndicator className="check">✓</DropdownMenu.ItemIndicator>
                    {t('topBar.hdrPreview')}
                  </DropdownMenu.CheckboxItem>
                  <HdrStatus requested={hdrRequested} />
                </>}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
          <button className={'icon-btn' + (comparing ? ' active' : '')} style={{ width: 34 }} disabled={!selection || filmCanvas} onClick={toggleCompare} title={filmCanvas ? t('topBar.beforeAfterIsUnavailableOnTheFilm') : t('helpBeforeAfter') + ' (Y)'}>
            <BeforeAfter />
          </button>
        </div>
        <div className="topbar-group">
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild disabled={zoomLocked}>
              <button className="zoom-pill" title={view.fit ? t('topBar.fittedToTheWindow') : t('topBar.zoom')} data-testid="zoom-pill">
                {selection ? `${pct}\u00a0%` : '—'}
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu" sideOffset={4}>
                <DropdownMenu.Item className="menu-item" onSelect={zoomToFit}>
                  <span className="check">{view.fit ? '✓' : ''}</span>
                  {t('helpFit')}
                </DropdownMenu.Item>
                {[0.25, 0.5, 1, 1.5, 2, 4].map((f) => (
                  <DropdownMenu.Item key={f} className="menu-item" onSelect={() => zoomTo(f)}>
                    <span className="check">{!view.fit && view.zoom === f ? '✓' : ''}</span>
                    {f * 100} %
                  </DropdownMenu.Item>
                ))}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
          <button className="icon-btn" disabled={zoomLocked || !selection} title={t('helpZoomOut') + ' (Ctrl+−)'} onClick={() => zoomStep(-1, currentFitZoom)}>
            <ZoomOut />
          </button>
          <button className="icon-btn" disabled={zoomLocked || !selection} title={t('helpZoomIn') + ' (Ctrl++)'} onClick={() => zoomStep(1, currentFitZoom)}>
            <ZoomIn />
          </button>
          <button className="icon-btn" title={rightCollapsed ? t('helpEditRailShow') : t('helpEditRailHide')} onClick={() => settingsStore.getState().set('rightCollapsed', !rightCollapsed)}>
            <SidebarRight />
          </button>
        </div>
        <div className="topbar-group">
          <button
            className="icon-btn topbar-help"
            title={t('topBar.keyboardShortcuts')}
            aria-label={t('dialogs.keyboardShortcuts')}
            onClick={() => setPages({ shortcutsOpen: true })}
            data-testid="topbar-help"
          >?</button>
        </div>
      </div>
      <div className="topbar-info">
        {selection && (
          <span
            className={'save-dot' + (savingEdits ? ' is-saving' : lastSavedAt ? ' is-saved' : '')}
            data-testid="save-state"
            title={saveLabel}
            aria-label={saveLabel}
          />
        )}
        <span className="bar-status" data-testid="status" title={status || info}>
          {developing ? '⏳ ' : ''}
          {status || info}
        </span>
        {selection && softProof.enabled && (
          <span
            className="soft-proof-badge"
            data-testid="soft-proof-badge"
            title={t('topBar.liveTargetSpaceSoftProofingIsActive')}
          >
            {softProofBadgeText}
          </span>
        )}
        {blockedProfiles.length > 0 && (
          <span className="bar-status" data-testid="missing-pack" title={t('topBar.aPinnedContentPackIsUnavailableIt')}>
            {t('topBar.packUnavailable')}: {blockedProfileLabel}
          </span>
        )}

        {selection && border && !borderStyle && (
          <span className="bar-status" data-testid="missing-border-pack" title={t('topBar.thisFrameIsShownWithoutItsCard')}>
            {t('topBar.missingBorderPack')}: {packLabel([border])}
          </span>
        )}
        {(profileReplacements.length > 0 || borderReplacement) && (
          <button className="pill-menu" data-testid="relink-pack" disabled={tool === 'crop' && profileReplacements.length > 0}
            title={t('topBar.thePinnedPackVersionIsUnavailableRe')} onClick={() => void relinkPacks()}>
            {t('topBar.reLinkPack')}: {packLabel(borderReplacement ? [...profileReplacements, borderReplacement] : profileReplacements)}
          </button>
        )}
        {externalConflict && <button className="pill-menu" data-testid="reload-external" onClick={() => void reloadExternalEdits()}>
          {t('topBar.reloadExternalEdits')}
        </button>}
      </div>
    </div>
  );
}
