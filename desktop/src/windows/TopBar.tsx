// TopBar.tsx — the canvas's own bar (`Windows/TopBar.swift`, v4):
// ◧ · import · export · select · crop · [Process] [Original] … status …
// before/after · [zoom %] · zoom out · zoom in · ◨
// Selection is orange, not grey (Capture One's convention).

import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { BeforeAfter, Crop, Cursor, Export, Import, SidebarLeft, SidebarRight, ZoomIn, ZoomOut } from '../controls/icons';
import { t, tz } from '../i18n';
import { canMakePair, makePair, currentFitZoom, openFolder, pairComplete, relinkPacks, reloadExternalEdits, setOriginal, setPages, setSoftProof, setTool, solveNow, toggleClippingWarnings, toggleCompare, toggleSoftProof, useSession, zoomStep, zoomTo, zoomToFit } from '../state/session';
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

export function TopBar() {
  const leftCollapsed = useSettings((s) => s.leftCollapsed);
  const rightCollapsed = useSettings((s) => s.rightCollapsed);
  const recent = useSettings((s) => s.recentFolders);
  const previewGamut = useSettings((s) => s.previewGamut);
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
    ? tz(
      `Soft Proof · ${softProofSpaceLabel} · OOG ${softProofOutPct} · Clip ${softProofClipPct}`,
      `软打样 · ${softProofSpaceLabel} · 超色域 ${softProofOutPct} · 裁切 ${softProofClipPct}`,
    )
    : softProofClipPct !== null
      ? tz(
        `Soft Proof · ${softProofSpaceLabel} · Clip ${softProofClipPct}`,
        `软打样 · ${softProofSpaceLabel} · 裁切 ${softProofClipPct}`,
      )
      : tz(`Soft Proof · ${softProofSpaceLabel}`, `软打样 · ${softProofSpaceLabel}`);
  const previewLabel = previewGamut === 'auto' ? `${tz('Auto', '自动')} · ${displayLabel}`
    : previewGamut === 'display-p3' && displaySpace !== 'display-p3' ? 'P3 → sRGB' : displayLabel;
  const previewHelp = tz(
    'Preview gamut only. Internal working space: ProPhoto RGB. Export uses its own recipe. Display P3 requires browser support; visible colours depend on the display. Unsupported previews use sRGB.',
    '仅切换窗口预览色域。内部工作空间：ProPhoto RGB。导出色域由导出预设决定。Display P3 需要浏览器支持，可见色域取决于显示器；不支持时回退为 sRGB。',
  );
  const saveLabel = savingEdits ? tz('Saving…', '保存中…')
    : lastSavedAt ? tz('Saved', '已保存') : tz('Not saved yet', '尚未保存');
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
          <button className="pill-menu library-entry" title={tz('Library (Ctrl+Shift+L)', '图库（Ctrl+Shift+L）')} onClick={() => showModule('library')} data-testid="library-button">
            <span aria-hidden="true">▦</span>
            <span>{tz('Library', '图库')}</span>
          </button>
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button className="icon-btn dim recent-button" title={tz('Open Recent', '最近打开')} aria-label={tz('Open Recent', '最近打开')} data-testid="recent-button">▾</button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu" sideOffset={4} align="start" data-testid="recent-menu">
                {recent.length === 0 && <div className="menu-label">{tz('No recent folders', '没有最近打开的文件夹')}</div>}
                {recent.map((dir) => (
                  <DropdownMenu.Item key={dir} className="menu-item" title={dir} onSelect={() => void openFolder(dir)}>
                    {baseName(dir) || dir}
                  </DropdownMenu.Item>
                ))}
                {recent.length > 0 && <>
                  <div className="menu-sep" />
                  <DropdownMenu.Item className="menu-item" onSelect={forgetRecentFolders}>{tz('Clear Menu', '清除列表')}</DropdownMenu.Item>
                </>}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
          <button className="icon-btn" title={t('helpExport') + ' (Ctrl+E)'} disabled={!selection || !exportReady} onClick={() => setPages({ exportOpen: true })} data-testid="export-button">
            <Export />
          </button>
        </div>
        <div className="topbar-group">
          <button className="pill-menu" disabled={!pairReady} onClick={() => void makePair()} title={tz(
            'Combine photos into a half-frame pair (Ctrl+J). Uses the first two selected photos in strip order; with one photo, add the second later. Source files stay unchanged.',
            '将照片拼成双图半格画面（Ctrl+J）。按胶片条顺序使用前两张已选照片；仅选一张时，可稍后添加第二张。原始文件不会修改。',
          )} data-testid="make-pair">{tz('Pair photos', '双图拼接')}</button>
          <button className={'icon-btn ' + (tool === 'select' ? 'active' : 'dim')} title={t('helpSelect') + ' (V)'} onClick={() => setTool('select')}>
            <Cursor />
          </button>
          <button className={'icon-btn ' + (tool === 'crop' || pairPlacing ? 'active' : 'dim')} title={tz('Crop (C)', '裁剪（C）')} onClick={() => setTool(tool === 'crop' ? 'select' : 'crop')} data-testid="crop-tool">
            <Crop />
          </button>
        </div>
        <div className="topbar-group topbar-process-group">
          <button
            className={'action-pill' + (engine && !developing && !blockedProfiles.length ? ' active' : '')}
            disabled={!engine || developing || !!blockedProfiles.length}
            onClick={() => void solveNow()}
            title={blockedProfileLabel
              ? tz(`Install content pack ${blockedProfileLabel} to develop this frame.`, `请安装内容包 ${blockedProfileLabel} 后再显影这张照片。`)
              : tz('Auto-exposure and the enlarger filter pack for this paper — print this frame.', '自动曝光并为这张相纸求解放大机滤色——印放这张照片。')}
            data-testid="process"
          >
            {t('actionSolve')}
          </button>
          <button className={'action-pill' + (original ? ' active' : '')} disabled={!selection || filmCanvas} onClick={() => setOriginal(!original)} title={filmCanvas ? tz('Use Framing to view the source with Film Edge or Date Back.', '使用取景功能查看带片边或日期后背的原始画面。') : tz('Show the current decode, before film simulation (hold Space).', '显示当前解码、未经胶片模拟的画面（按住空格键）。')}>
            {t('actionOriginal')}
          </button>
        </div>
        <div className="topbar-group topbar-display-group">
          <button type="button" className={'action-pill' + (clippingWarnings ? ' active' : '')} disabled={!selection}
            aria-pressed={clippingWarnings} onClick={toggleClippingWarnings} data-testid="clipping-warnings"
            title={tz('Clipping warnings (J). Red for highlights, blue for shadows, magenta for both.',
              '裁切警示（J）。红色表示高光，蓝色表示阴影，品红表示两者同时裁切。')}>
            {tz('Clipping', '裁切警示')}
          </button>
          <button
            className={'zoom-pill soft-proof-toggle' + (softProof.enabled ? ' active' : '')}
            disabled={!selection || !softProofSupported}
            aria-pressed={softProof.enabled}
            onClick={toggleSoftProof}
            title={tz(
              'Soft-proof target export color space on the live canvas (pure view state; never modifies the Sidecar).',
              '在显影画布实时软打样目标导出色域（纯视图状态，绝不修改 Sidecar 编辑记录）。',
            )}
            data-testid="soft-proof-toggle"
          >
            {tz('Proof', '软打样')}
          </button>
          {softProof.enabled && (
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  className="zoom-pill soft-proof-space"
                  disabled={!selection || !softProofSupported}
                  aria-label={tz('Soft-proof target color space', '软打样目标色域')}
                  title={tz('Choose target color space for soft proofing', '选择软打样目标色域')}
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
                aria-label={tz('Preview gamut', '预览色域')} data-testid="preview-gamut">{previewLabel}</button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu" sideOffset={4}>
                {(['auto', 'srgb', 'display-p3'] as PreviewGamut[]).map((gamut) => (
                  <DropdownMenu.Item key={gamut} className="menu-item" onSelect={() => settingsStore.getState().set('previewGamut', gamut)}>
                    <span className="check">{previewGamut === gamut ? '✓' : ''}</span>
                    {gamut === 'auto' ? tz('Automatic', '自动') : gamut === 'srgb' ? 'sRGB' : 'Display P3'}
                  </DropdownMenu.Item>
                ))}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
          <button className={'icon-btn' + (comparing ? ' active' : '')} style={{ width: 34 }} disabled={!selection || filmCanvas} onClick={toggleCompare} title={filmCanvas ? tz('Before/after is unavailable on the film canvas.', '胶片画布暂不支持前后对照。') : t('helpBeforeAfter') + ' (Y)'}>
            <BeforeAfter />
          </button>
        </div>
        <div className="topbar-group">
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild disabled={zoomLocked}>
              <button className="zoom-pill" title={view.fit ? tz('Fitted to the window (,)', '适合窗口（,）') : tz('Zoom', '缩放')} data-testid="zoom-pill">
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
            title={tz('Keyboard shortcuts (?)', '键盘快捷键（?）')}
            aria-label={tz('Keyboard shortcuts', '键盘快捷键')}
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
            title={tz(
              'Live target-space soft proofing is active. Out-of-gamut (OOG) and clipping shares are measured in the target export space without changing your edits.',
              '显影画布目标色域软打样已开启。超色域与裁切比例按目标导出空间统计，不会改动照片编辑记录。',
            )}
          >
            {softProofBadgeText}
          </span>
        )}
        {blockedProfiles.length > 0 && (
          <span className="bar-status" data-testid="missing-pack" title={tz(
            'A pinned content pack is unavailable. It may be missing, disabled or incompatible.',
            '锁定的内容包不可用，可能未安装、已禁用或不兼容。',
          )}>
            {tz('Pack unavailable', '内容包不可用')}: {blockedProfileLabel}
          </span>
        )}

        {selection && border && !borderStyle && (
          <span className="bar-status" data-testid="missing-border-pack" title={tz(
            'This frame is shown without its card. Install the named border pack or explicitly choose another border.',
            '这张照片暂不显示卡片。请安装指定的边框包，或手动选择其他边框。',
          )}>
            {tz('Missing border pack', '缺失边框包')}: {packLabel([border])}
          </span>
        )}
        {(profileReplacements.length > 0 || borderReplacement) && (
          <button className="pill-menu" data-testid="relink-pack" title={tz(
            'The pinned pack version is unavailable. Re-linking uses the active version; the picture may change.',
            '锁定的内容包版本不可用。重新链接将使用当前版本，画面可能改变。',
          )} onClick={() => void relinkPacks()}>
            {tz('Re-link pack', '重新链接内容包')}: {packLabel(borderReplacement ? [...profileReplacements, borderReplacement] : profileReplacements)}
          </button>
        )}
        {externalConflict && <button className="pill-menu" data-testid="reload-external" onClick={() => void reloadExternalEdits()}>
          {tz('Reload external edits…', '重新加载外部编辑…')}
        </button>}
      </div>
    </div>
  );
}
