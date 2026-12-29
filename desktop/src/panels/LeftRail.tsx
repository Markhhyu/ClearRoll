// LeftRail.tsx — "Film and Print" (`Panels/LeftPanel.swift`):
// Navigator · Settings Clipboard · Film · Film Edge · Date Back · Print · Crop
// · Enlarger. Everything here runs in the engine except Crop (geometry, one
// draw).

import { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { ScrubSlider, Section, ToggleRow, PillMenu, Checkbox, signed } from '../controls/controls';
import { FlipH, FlipV, RotateLeft, RotateRight } from '../controls/icons';
import { useFlow } from '../state/photoFlow';
import { t, localizedName, useI18n } from '../i18n';
import {
  copySettings,
  pasteSettings,
  setGeometry,
  beginGeometryGesture,
  setPages,
  setParams,
  selectFilmStock,
  resetFilmStock,
  toggleNoFilm,
  canChooseProcessVersion,
  setProcessVersion,
  selectPrintStock,
  syncSettings,
  useSession,
  zoomToFit,
  sessionStore,
  setView,
  setTool,
  changeFilmBody,
  advanceFilm,
  flipFilmGate,
  enlargerParams,
  setEnlarger,
  resetEnlarger,
  updatePair,
  setFrameBorder,
  canMakePair,
  makePair,
  requestAutoLevel,
  type AutoLevelStatus,
} from '../state/session';
import { toolGeometry } from '../state/geometry';
import { DEFAULT_PROCESS_VERSION, LINEAR_PROCESS_VERSION, sidecarProcessVersion } from '@shared/sidecar';
import { EDGE_FORMATS, dateCamera, dateEffective, datePrints, edgeEffective, stockSupportsEdge } from '@shared/filmEdge';
import { CLIPBOARD_GROUPS, type ClipboardGroup } from '@shared/clipboard';
import {
  CROP_ASPECT_PICKER,
  type CropAspect,
  aspectCanonical,
  aspectHasOrientation,
  aspectLabel,
  aspectTransposed,
  cropIsPortrait,
  outputSize,
  straightened,
  turned,
  withAspect,
  withPickerAspect,
} from '@shared/geometry';
import { clamp, edrFilmMismatch, supportsTriXD76 } from '@shared/params';
import { useOutput } from '../canvas/output';
import { paintOutput } from '../image/colorSpace';
import { FilmTrials } from './FilmTrials';
import { TrialMatrix } from './TrialMatrix';
import { PresetSection } from './PresetSection';
import { useFramePaperStyle, usePaperStyles } from '../state/borders';
import { StockList } from './StockList';
import { settingsStore, useSettings } from '../state/settings';
import { unsupportedReason } from './gate';
import { PairSection } from './PairSection';
import {
  INSTANT_PAPER_GROUPS,
  instantFrameFamily,
  instantPaperPaint,
  type InstantFrameFamily,
  type InstantPaperGroup,
} from '@shared/instantFrame';
const CollageDialog = lazy(() => import('../export/CollageDialog').then((m) => ({ default: m.CollageDialog })));
import { InstantCaptionEditor } from './InstantCaptionEditor';
import { InstantPrintFit } from './InstantPrintFit';

export function LeftRail() {
  const { t: tr } = useI18n();
  return (
    <aside className="rail left" data-testid="left-rail">
      <div className="rail-header">{tr('railFilmAndPrint')}</div>
      <div className="hairline" />
      <div className="rail-scroll">
        <NavigatorSection />
        <PairSection />
        <FilmSection />
        <PresetSection />
        <PrintSection />
        <EnlargerSection />
        <CropSection />
        <ClipboardSection />
        <FilmEdgeSection />
        <DateBackSection />
      </div>
    </aside>
  );
}

// ---------------------------------------------------------------- Navigator

function NavigatorSection() {
  const out = useOutput();
  const view = useSession((s) => s.view);
  const canvasPx = useSession((s) => s.canvasPx);
  const native = useSession((s) => s.nativeSize);
  const geometry = useSession(toolGeometry);
  const o = native ? outputSize(geometry, native) : null;
  // The part of the output the canvas shows, in output uv.
  const vis =
    o && !view.fit
      ? (() => {
          const w = Math.min(1, canvasPx.width / (o.width * view.zoom));
          const h = Math.min(1, canvasPx.height / (o.height * view.zoom));
          return { x: clamp(view.cx - w / 2, 0, 1 - w), y: clamp(view.cy - h / 2, 0, 1 - h), w, h };
        })()
      : null;
  const navRectRef = useRef<{ left: number; top: number; width: number; height: number } | null>(null);
  const navDraggingRef = useRef(false);
  const navRafRef = useRef<number | null>(null);
  const navPendingRef = useRef<{ clientX: number; clientY: number } | null>(null);

  const applyPan = (clientX: number, clientY: number, r: { left: number; top: number; width: number; height: number }) => {
    if (!o || !out) return;
    // The output is letterboxed inside the well (object-fit: contain).
    const k = Math.min(r.width / out.width, r.height / out.height);
    const ox = (r.width - out.width * k) / 2;
    const oy = (r.height - out.height * k) / 2;
    const u = clamp((clientX - r.left - ox) / (out.width * k), 0, 1);
    const v = clamp((clientY - r.top - oy) / (out.height * k), 0, 1);
    const s = sessionStore.getState().view;
    setView({ fit: false, zoom: s.fit ? Math.max(1, sessionStore.getState().fitZoom * 2) : s.zoom, cx: u, cy: v });
  };
  const flushNavPan = () => {
    if (navRafRef.current !== null) {
      cancelAnimationFrame(navRafRef.current);
      navRafRef.current = null;
    }
    const p = navPendingRef.current;
    const r = navRectRef.current;
    navPendingRef.current = null;
    if (p && r) applyPan(p.clientX, p.clientY, r);
  };
  const endNavPan = () => {
    if (!navDraggingRef.current) return;
    navDraggingRef.current = false;
    flushNavPan();
    navRectRef.current = null;
  };
  useEffect(() => () => {
    if (navRafRef.current !== null) cancelAnimationFrame(navRafRef.current);
  }, []);
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = ref.current;
    if (!c) return;
    if (!out) {
      c.width = 1;
      c.height = 1;
      return;
    }
    paintOutput(c, out);
  }, [out]);
  return (
    <Section id="navigator" title={t('sectionNavigator')}>
      <div
        className="navigator"
        data-testid="navigator"
        onPointerDown={(e) => {
          if (e.button !== 0 || !o || !out) return;
          e.currentTarget.setPointerCapture?.(e.pointerId);
          const r = e.currentTarget.getBoundingClientRect();
          navRectRef.current = { left: r.left, top: r.top, width: Math.max(1, r.width), height: Math.max(1, r.height) };
          navDraggingRef.current = true;
          applyPan(e.clientX, e.clientY, navRectRef.current);
        }}
        onPointerMove={(e) => {
          if (!navDraggingRef.current || !navRectRef.current) return;
          navPendingRef.current = { clientX: e.clientX, clientY: e.clientY };
          if (navRafRef.current === null) {
            navRafRef.current = requestAnimationFrame(() => {
              navRafRef.current = null;
              const p = navPendingRef.current;
              const r = navRectRef.current;
              navPendingRef.current = null;
              if (p && r) applyPan(p.clientX, p.clientY, r);
            });
          }
        }}
        onPointerUp={endNavPan}
        onPointerCancel={endNavPan}
        onLostPointerCapture={endNavPan}
      >
        <canvas ref={ref} key={out?.colorSpace ?? 'srgb'} />
        {vis && out && <NavigatorBox vis={vis} aspect={out.width / out.height} />}
        <button className="navigator-fit" onClick={zoomToFit} title={t('leftRail.fit')}>
          {view.fit ? t('helpFit') : `${Math.round(view.zoom * 100)} %`}
        </button>
      </div>
    </Section>
  );
}

function NavigatorBox({ vis, aspect }: { vis: { x: number; y: number; w: number; h: number }; aspect: number }) {
  // Drawn in the well's own box: the picture's letterbox is computed by CSS
  // with a percentage-based inner frame of the same aspect.
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', pointerEvents: 'none' }}>
      <div style={{ position: 'relative', aspectRatio: String(aspect), maxWidth: '100%', maxHeight: '100%', width: aspect >= 203 / 183 ? '100%' : 'auto', height: aspect >= 203 / 183 ? 'auto' : '100%' }}>
        <div
          style={{
            position: 'absolute',
            left: `${vis.x * 100}%`,
            top: `${vis.y * 100}%`,
            width: `${vis.w * 100}%`,
            height: `${vis.h * 100}%`,
            border: '1px solid var(--accent)',
          }}
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Clipboard

const GROUP_LABEL: Record<ClipboardGroup, () => string> = {
  filmAndPaper: () => t('clipFilmAndPaper'),
  development: () => t('leftRail.development'),
  exposure: () => t('clipExposure'),
  whiteBalance: () => t('clipWhiteBalance'),
  filmEffects: () => t('clipFilmEffects'),
  printEffects: () => t('clipPrintEffects'),
  scannerAndMask: () => t('leftRail.scannerOptics'),
  scenePlacement: () => t('clipScenePlacement'),
  postGrade: () => t('leftRail.postDevGrade'),
  localMasks: () => t('leftRail.localMasks'),
  printDodgeBurn: () => t('leftRail.printDodgeBurn'),
  geometry: () => t('leftRail.cropGeometry'),
  framing: () => t('leftRail.bordersFraming'),
};

function ClipboardSection() {
  const pinned = useFlow(s => !!s.source);
  const groups = useSession((s) => s.clipboardGroups);
  const clip = useSession((s) => s.clipboard);
  const picked = useSession((s) => s.picked);
  const selection = useSession((s) => s.selection);
  const others = picked.filter((p) => p !== selection).length;
  const toggle = (g: ClipboardGroup) =>
    setPages({ clipboardGroups: groups.includes(g) ? groups.filter((x) => x !== g) : CLIPBOARD_GROUPS.filter((x) => x === g || groups.includes(x)) });
  return (
    <Section id="clipboard" title={t('sectionClipboard')}>
      {CLIPBOARD_GROUPS.map((g) => (
        <div className="row toggle-row" key={g} data-testid={`clipboard-group-${g}`}>
          <span className="row-label">{GROUP_LABEL[g]()}</span>
          <Checkbox on={groups.includes(g)} onChange={() => toggle(g)} label={GROUP_LABEL[g]()} />
        </div>
      ))}
      <div className="row clipboard-actions">
        <button className="btn" disabled={!selection || !groups.length} onClick={copySettings} title={t('clipCopyHelp')}>
          {t('clipCopy')}
        </button>
        <button className="btn" disabled={!clip || !selection || (pinned && others > 0)} onClick={() => void pasteSettings()}>
          {others > 0 ? t('clipPasteTo').replace('%d', String(others + 1)) : t('clipPaste')}
        </button>
        {!pinned && <button className="btn" disabled={!selection || others === 0 || !groups.length} onClick={() => void syncSettings()}>
          {others > 0 ? t('clipSyncTo').replace('%d', String(others)) : t('clipSync')}
        </button>}
      </div>
      <div className="caption">{clip ? t('leftRail.holdsGroups', { sourceName: clip.sourceName, value: clip.groups.length }) : t('clipEmpty')}</div>
    </Section>
  );
}

// --------------------------------------------------------------------- Film

function showFilmControl(section: 'camera' | 'development') {
  const settings = settingsStore.getState();
  settings.set('rightCollapsed', false);
  const tab = section === 'camera' ? 'preDev' : 'film';
  settings.set('parametersTab', tab);
  if (settings.railSoloMode) settings.setSoloSection(tab, section);
  else if (settings.collapsedSections[section]) settings.toggleSection(section);
  requestAnimationFrame(() => document.querySelector(`[data-section="${section}"]`)?.scrollIntoView({ block: 'nearest' }));
}

function FilmSection() {
  const pinned = useFlow(s => !!s.source);
  const others = useSession((s) => s.picked.filter((path) => path !== s.selection).length);
  const trialPath = useSession((s) => s.selection);
  const picked = useSession((s) => s.picked);
  const d76 = useSession((s) => supportsTriXD76(s.sidecar.params, s.gate));
  const catalog = useSession((s) => s.catalog);
  const film = useSession((s) => s.sidecar.params.filmStock);
  const noFilm = useSession((s) => s.sidecar.noFilm);
  const hello = useSession((s) => s.hello);
  const linearProcess = useSession((s) => sidecarProcessVersion(s.sidecar) === LINEAR_PROCESS_VERSION);
  const canChooseProcess = useSession((s) =>
    s.hello?.process_versions?.includes(LINEAR_PROCESS_VERSION) === true && canChooseProcessVersion(s));
  const canBypass = useSession((s) => s.gate.noFilm && !s.pair && !!s.selection && !s.batchExporting);
  const supportsBypass = useSession((s) => s.gate.noFilm);
  const instant = instantFrameFamily(film);
  const [tab, setTab] = useState<'film' | 'instant'>(() => (instant ? 'instant' : 'film'));
  const previousFilm = useRef(film);
  const [collageOpen, setCollageOpen] = useState(false);
  useEffect(() => {
    // A frame that opens on an instant stock should show that tab; browsing
    // away from it stays put until the stock itself changes.
    if (previousFilm.current === film) return;
    previousFilm.current = film;
    setTab(instant ? 'instant' : 'film');
  }, [film, instant]);
  const filmRows = catalog.filmGroups()
    .map((g) => ({ ...g, films: g.films.filter((f) => !instantFrameFamily(f.id)) }))
    .filter((g) => g.films.length > 0)
    .flatMap((g) => [
      { id: '__g' + g.title, name: g.title === 'Positive' ? t('filmGroupPositive') : g.title === 'Black & White' ? t('leftRail.blackWhite') : t('filmGroupNegative'), header: true },
      ...g.films.map((f) => ({ id: f.id, name: f.name, cine: f.use === 'cine', cover: catalog.coverURL(f.id) })),
    ]);
  const instantRows = (() => {
    const stocks = catalog.films.filter((f) => instantFrameFamily(f.id));
    const group = (title: string, test: (id: string) => boolean) => {
      const rows = stocks.filter((f) => test(f.id)).map((f) => ({
        id: f.id, name: f.name, cine: f.use === 'cine', cover: catalog.coverURL(f.id),
      }));
      return rows.length ? [{ id: `__g${title}`, name: title, header: true }, ...rows] : [];
    };
    return [
      ...group(t('leftRail.polaroid'), (id) => id.startsWith('polaroid_')),
      ...group('Instax', (id) => id.startsWith('fujifilm_instax_')),
    ];
  })();
  const collageFrames = useMemo(() => {
    const list = [...picked];
    if (trialPath && !list.includes(trialPath)) list.push(trialPath);
    return list.slice(0, 9);
  }, [picked, trialPath]);
  const paperSupported = !hello || !hello.frame_options || hello.frame_options.includes('instant-paper');
  // The header's arrow and the menu item say the same thing in words (FilmSection.swift, §8.3).
  const resetHelp = t('leftRail.resetTheFilmStockToPortra400');
  return (
    <Section
      id="film"
      title={t('sectionFilm')}
      onReset={resetFilmStock}
      resetHelp={resetHelp}
      menu={[
        { label: t('leftRail.donTApplyFilmSimulation'), checked: noFilm,
          disabled: !canBypass, onSelect: toggleNoFilm, testId: 'no-film-toggle' },
        ...(hello?.process_versions?.includes(LINEAR_PROCESS_VERSION) ? [{
          label: t('leftRail.linearImageProcessingPv2'), checked: linearProcess,
          disabled: !canChooseProcess,
          onSelect: () => setProcessVersion(linearProcess ? DEFAULT_PROCESS_VERSION : LINEAR_PROCESS_VERSION),
          testId: 'linear-process-toggle',
        }] : []),
        { label: resetHelp, onSelect: resetFilmStock, divider: true },
        {
          label: t('helpUseFilmPaper'),
          disabled: !catalog.stock(film)?.targetPrint,
          onSelect: () => {
            const tp = catalog.stock(film)?.targetPrint;
            if (tp) selectPrintStock(tp);
          },
        },
      ]}
    >
      <FilmTrials key={trialPath} />
      <TrialMatrix />
      <div className="film-tabs" role="tablist" aria-label={t('leftRail.filmAndInstant')}>
        <button
          role="tab"
          aria-selected={tab === 'film'}
          className={'film-tab' + (tab === 'film' ? ' on' : '')}
          data-testid="film-tab-film"
          onClick={() => setTab('film')}
        >
          {t('sectionFilm')}
        </button>
        <button
          role="tab"
          aria-selected={tab === 'instant'}
          className={'film-tab' + (tab === 'instant' ? ' on' : '')}
          data-testid="film-tab-instant"
          onClick={() => setTab('instant')}
        >
          {t('leftRail.instant')}
          {instantRows.some((row) => !('header' in row)) && <span className="film-tab-count">{instantRows.filter((row) => !('header' in row)).length}</span>}
        </button>
      </div>
      {tab === 'film' ? (
        <>
          <StockList rows={filmRows} selected={film} onSelect={selectFilmStock} testId="film-list" searchPlaceholder={t('leftRail.searchFilms')} />
          {!noFilm && <div className="film-actions">
            <button className="btn" onClick={() => showFilmControl('camera')}>{t('leftRail.filmExposureEv')}</button>
            {!pinned && others > 0 && <button className="btn" onClick={() => void syncSettings(['filmAndPaper', 'development'])}>
              {t('leftRail.syncFilmPaperAndDevelopmentTo', { others })}
            </button>}
            {d76 && <button className="btn" onClick={() => showFilmControl('development')}>{t('leftRail.d76Development')}</button>}
          </div>}
        </>
      ) : (
        <>
          <StockList rows={instantRows} selected={film} onSelect={selectFilmStock} testId="instant-film-list" searchPlaceholder={t('leftRail.searchInstantFilm')} />
          <InstantPrintFit testIdPrefix="tab-" />
          <InstantCaptionEditor testIdPrefix="tab-" />
          <PaperPicker family={instant} paperSupported={paperSupported} />
          {!noFilm && <div className="film-actions">
            <button className="btn" onClick={() => showFilmControl('camera')}>{t('leftRail.filmExposureEv')}</button>
            <button
              className="btn"
              data-testid="open-instant-collage"
              disabled={collageFrames.length < 2}
              title={collageFrames.length < 2 ? t('exportPage.pickAtLeastTwoFramesInThe') : undefined}
              onClick={() => setCollageOpen(true)}
            >
              {t('exportPage.instantCollage')}
            </button>
          </div>}
          <p className="caption">
            {collageFrames.length < 2
              ? t('leftRail.toMakeACollageMultiSelectTwo')
              : t('leftRail.framesReadyForACollage', { value: collageFrames.length })}
          </p>
          {!paperSupported && <p className="caption">{t('leftRail.updateTheEngineToWriteTheChosen')}</p>}
        </>
      )}
      {collageOpen && (
        <Suspense fallback={null}>
          <CollageDialog frames={collageFrames} onClose={() => setCollageOpen(false)} />
        </Suspense>
      )}
      {noFilm && <p className="caption" data-testid="no-film-state">{supportsBypass
        ? t('leftRail.filmSimulationIsOffPostProcessingAnd')
        : t('leftRail.thisEngineCannotShowThisSavedSource')}</p>}
    </Section>
  );
}

// ------------------------------------------------------------- Paper borders

/**
 * The paper borders, grouped and shown as little cards rather than a list:
 * the point of a border is what it looks like.
 */
function PaperPicker({ family, paperSupported }: { family: InstantFrameFamily | null; paperSupported: boolean }) {
  const setting = useSettings((s) => s.instantPaper);
  const frameBorder = useSession((s) => s.sidecar.border);
  const paper = frameBorder ?? setting;
  const ref = useSession((s) => s.sidecar.packs?.border);
  const current = useFramePaperStyle(paper, ref);
  const [group, setGroup] = useState<InstantPaperGroup>(current?.group ?? 'classic');
  const swatchFamily: InstantFrameFamily = family ?? 'polaroid600';
  const allStyles = usePaperStyles((s) => s.styles);
  const styles = allStyles.filter((style) => style.group === group);
  return (
    <div className="paper-picker" data-testid="instant-paper-picker">
      <div className="paper-picker-head">
        <span className="paper-picker-title">{t('leftRail.paperBorder')}</span>
        <span className="caption">{t('leftRail.styles', { value: allStyles.length })}</span>
      </div>
      <div className="paper-groups">
        {INSTANT_PAPER_GROUPS.map((g) => (
          <button
            key={g.id}
            className={'chip' + (g.id === group ? ' on' : '')}
            aria-pressed={g.id === group}
            onClick={() => setGroup(g.id)}
          >
            {t(g.name)}
          </button>
        ))}
      </div>
      <div className="paper-grid" role="listbox" aria-label={t('leftRail.paperBorder')}>
        {styles.map((style) => {
          const paint = instantPaperPaint(style, swatchFamily);
          const name = localizedName(style.name);
          const selected = current?.id === style.id && current.pack?.id === style.pack?.id
            && current.pack?.version === style.pack?.version;
          return (
            <button
              key={style.id}
              role="option"
              aria-selected={selected}
              className={'paper-swatch' + (selected ? ' on' : '')}
              title={name}
              data-paper={style.id}
              onClick={() => setFrameBorder(style.id)}
            >
              <span className="paper-card" style={paint}>
                <span className="paper-window" />
              </span>
              <span className="paper-swatch-name">{name}</span>
            </button>
          );
        })}
      </div>
      {current?.auto && <p className="caption">{t('leftRail.stockWhiteUsesThePaperThatBelongs')}</p>}
      {!paperSupported && <p className="caption">{t('leftRail.previewOnlyThisEngineCannotExportA')}</p>}
    </div>
  );
}

// ----------------------------------------------------- Film Edge, Date Back

function FilmEdgeSection() {
  const gate = useSession((s) => s.gate);
  const fe = useSession((s) => s.sidecar.params.filmEdge);
  const stock = useSession((s) => s.catalog.stock(s.sidecar.params.filmStock));
  const tool = useSession((s) => s.tool);
  const selection = useSession((s) => s.selection);
  const pair = useSession((s) => s.pair);
  const reason = unsupportedReason('overscan', gate.overscan);
  const set = (patch: Partial<typeof fe>) => { if (gate.overscan) setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, ...patch } })); };
  const off = !gate.overscan || !fe.active;
  return (
    <Section id="filmEdge" title={t('sectionFilmEdge')} unsupported={reason}>
      <ToggleRow label={t('sectionFilmEdge')} on={fe.active} disabled={!gate.overscan} reason={reason ?? undefined} onChange={(v) => set({ active: v })} testId="film-edge-enable" />
      <PillMenu
        label={t('edgeFormat')}
        value={fe.format}
        disabled={off || !!pair}
        options={EDGE_FORMATS.map((v) => ({ value: v.id, label: v.id === '135_half' ? t('leftRail.halfFrame') : v.label, group: v.gauge, disabled: !stockSupportsEdge(stock, v.id) }))}
        onChange={(v) => set({ format: v })}
        testId="film-edge-format"
      />
      <PillMenu
        label={t('edgeView')}
        value={fe.view}
        disabled={off}
        options={[
          { value: 'strip', label: t('edgeViewStrip') },
          { value: 'filed', label: t('edgeViewFiled') },
        ]}
        onChange={(v) => set({ view: v })}
      />
      {!pair && <div className="row"><span className="row-label">{t('leftRail.framing')}</span>
        <button className="pill-menu" disabled={off || !selection} onClick={() => setTool(tool === 'crop' ? 'select' : 'crop')}>{tool === 'crop' ? t('leftRail.done') : t('leftRail.frame')}</button>
        <button className="icon-btn" disabled={off || !selection} onClick={flipFilmGate} title={t('leftRail.swapGateOrientation')}>↔</button></div>}
      {!pair && fe.format === '135_half' && <button className="pill-menu" disabled={off || !canMakePair()} onClick={() => void makePair(true)}>{t('leftRail.addASecondHalfFrame')}</button>}
      <PillMenu label={t('leftRail.gate')} value={fe.gate} disabled={off} options={[
        ['auto', t('leftRail.camera')], ['square', t('leftRail.square')], ['rounded', t('edgeGateRounded')], ['eared', t('leftRail.eared')], ['shouldered', t('leftRail.shouldered')], ['kicked', t('leftRail.kicked')],
      ].map(([value, label]) => ({ value: value!, label: label! }))} onChange={(v) => set({ gate: v })} />
      <PillMenu label={t('leftRail.perforations')} value={fe.holes} disabled={off} options={[{ value: 'white', label: t('edgeHolesWhite') }, { value: 'black', label: t('edgeHolesBlack') }]} onChange={(v) => set({ holes: v })} />
      <div className="row"><span className="row-label">{t('leftRail.cameraBody')} <span className="num">{fe.cameraSeed}</span></span><button className="pill-menu" disabled={off} onClick={changeFilmBody}>{t('edgeAnother')}</button></div>
      <div className="row"><span className="row-label">{t('leftRail.filmAdvance')}</span><button className="pill-menu" disabled={off} onClick={advanceFilm}>{t('leftRail.another')}</button></div>
      <ScrubSlider label={t('leftRail.frameNumber')} sublabel={t('leftRail.0Automatic')} value={fe.frameNumber} disabled={off} range={[0, 99]} snap={1} format={(v) => String(Math.round(v))} onChange={(v) => set({ frameNumber: Math.round(v) })} />
      <ScrubSlider label={t('edgeFog')} value={fe.fog} disabled={off} range={[0, 4]} zero={1} onChange={(v) => set({ fog: v })} />
      <ScrubSlider label={t('leftRail.lensFalloff')} value={fe.falloff} disabled={off} range={[0, 1.5]} zero={0} snap={0.05} format={(v) => v.toFixed(2)} onChange={(v) => set({ falloff: v })} testId="edge-falloff" />
      <ScrubSlider label={t('edgeLeaks')} value={fe.leaks} disabled={off} range={[0, 4]} onChange={(v) => set({ leaks: v })} />
      {fe.active && <p className="caption">{fe.edgeText}{fe.fNumber > 0 ? ` · f/${fe.fNumber}` : ''}</p>}
    </Section>
  );
}

function DateBackSection() {
  const gate = useSession((s) => s.gate);
  const d = useSession((s) => s.sidecar.params.dateBack);
  const edge = useSession((s) => s.sidecar.params.filmEdge);
  const reason = unsupportedReason('date_imprint', gate.dateImprint);
  const set = (patch: Partial<typeof d>) => { if (gate.dateImprint) setParams((p) => ({ ...p, dateBack: { ...p.dateBack, ...patch } })); };
  const camera = dateCamera(d, edge, gate), off = !gate.dateImprint || !d.active;
  const medium = camera?.gauge === '120';
  const effective = dateEffective(d, edge, gate);
  return (
    <Section id="dateBack" title={t('sectionDateBack')} unsupported={reason}>
      <ToggleRow label={t('dateImprint')} on={d.active} disabled={!gate.dateImprint} reason={reason ?? undefined} onChange={(v) => set({ active: v })} testId="date-back-enable" />
      <PillMenu
        label={t('dateFace')}
        value={d.face}
        disabled={off}
        options={[
          { value: 'lcd', label: 'LCD' },
          { value: 'dots', label: t('dateFaceDots') },
          { value: 'data', label: t('dateFaceData') },
        ].map((v) => ({ ...v, disabled: !datePrints(v.value, d, edge, gate) }))}
        onChange={(v) => set({ face: v })}
      />
      <PillMenu label={t('leftRail.dateOrder')} value={d.order} disabled={off || d.face === 'data'} options={[{ value: 'japan', label: t('leftRail.yearMonthDay') }, { value: 'us', label: t('leftRail.monthDayYear') }]} onChange={(v) => set({ order: v })} />
      <ToggleRow label={t('dateWithData')} on={d.withData} disabled={off || d.face === 'data' || !datePrints('data', d, edge, gate)} onChange={(v) => set({ withData: v })} />
      <PillMenu label={t('leftRail.placement')} value={d.placement} disabled={off || medium || d.face === 'data'} options={[{ value: 'frame', label: t('leftRail.inPicture') }, { value: 'rebate', label: t('leftRail.filmMargin'), disabled: !edgeEffective(edge, gate) }]} onChange={(v) => set({ placement: v })} />
      {!medium && d.face !== 'data' && <PillMenu
        label={t('dateCorner')}
        value={d.corner}
        disabled={off}
        options={['br', 'bl', 'tr', 'tl'].map((v) => ({ value: v, label: v.toUpperCase() }))}
        onChange={(v) => set({ corner: v })}
      />}
      <ScrubSlider label={t('dateSize')} value={d.size} disabled={off} range={[0.4, camera?.id === '135_half' && d.face === 'data' ? 1 : 3]} zero={1} onChange={(v) => set({ size: v })} />
      <ScrubSlider label={t('dateBrightness')} sublabel={t('dateStops')} value={d.brightnessEV} disabled={off} range={[-2, 8]} zero={3.5} onChange={(v) => set({ brightnessEV: v })} />
      {d.active && <p className="caption">{!effective ? t('leftRail.thisCameraPlacementNeedsACompatibleFilm') : d.text || t('leftRail.noCaptureDateOrShootingDataIn')}{medium && effective ? t('leftRail.printsOnTheFilmMargin') : ''}</p>}
    </Section>
  );
}

// -------------------------------------------------------------------- Print

const POSITIVE_ID = '__positive';
const DIGITAL_ID = '__digital';

function PrintSection() {
  const catalog = useSession((s) => s.catalog);
  const p = useSession((s) => s.sidecar.params);
  const gate = useSession((s) => s.gate);
  const positive = catalog.isPositive(p.filmStock);
  const positiveReason = t('reasonPositiveFilmDisablesPaper');
  const silverPaper = catalog.isMonochrome(p.printStock);
  const edrMismatch = edrFilmMismatch(p.filmStock, p.printStock, catalog);
  const edrCalName = edrMismatch ? (catalog.stock(edrMismatch)?.name ?? edrMismatch) : '';
  const edrScanOrDi = p.scanFilm || positive || p.digitalIntermediate;
  const edrDisabled = edrScanOrDi || silverPaper || edrMismatch !== null;
  const edrReason = silverPaper
    ? t('leftRail.edrIsNotCalibratedForSilverPaper')
    : edrScanOrDi
      ? t('reasonEDRDisabledInScanFilm')
      : t('leftRail.edrOnThisPaperIsCalibratedFor', { edrCalName });
  const linearProcess = useSession((s) => sidecarProcessVersion(s.sidecar) === LINEAR_PROCESS_VERSION);
  const diReason = linearProcess
    ? t('leftRail.digitalIntermediateUsesProcessVersion1')
    : unsupportedReason('digital_intermediate', gate.digitalIntermediate);
  const rows = [
    ...catalog.paperGroups().flatMap((g) =>
      g.papers.length
        ? [
            { id: '__g' + g.title, name: g.title === 'Still' ? t('printGroupStill') : t('printGroupCine'), header: true },
            ...g.papers.map((s) => ({ id: s.id, name: s.name, cine: s.use === 'cine',
              disabled: positive || !catalog.canPrint(p.filmStock, s.id),
              reason: positive ? positiveReason : s.monochrome
                ? t('leftRail.aBlackAndWhitePaperChooseA')
                : t('leftRail.aColourPaperABlackAndWhite'),
            })),
          ]
        : [],
    ),
    { id: '__gDigital', name: t('printGroupDigital'), header: true },
    { id: DIGITAL_ID, name: t('printDigitalIntermediate'), disabled: positive || !!diReason, reason: diReason ?? positiveReason },
    { id: '__gPositive', name: t('filmGroupPositive'), header: true },
    { id: POSITIVE_ID, name: t('printNone') },
  ];
  const selected = p.scanFilm || positive ? POSITIVE_ID : p.digitalIntermediate && gate.digitalIntermediate ? DIGITAL_ID : p.printStock;
  return (
    <Section id="print" title={t('sectionPrint')}>
      <StockList
        rows={rows}
        selected={selected}
        testId="paper-list"
        searchPlaceholder={t('leftRail.searchPapers')}
        onSelect={(id) => {
          if (id === POSITIVE_ID) setParams((q) => ({ ...q, scanFilm: true, digitalIntermediate: false }));
          else if (id === DIGITAL_ID) setParams((q) => ({ ...q, scanFilm: false, digitalIntermediate: true }));
          else selectPrintStock(id);
        }}
      />
      <ToggleRow label={t('printEffects')} on={p.printEffects} onChange={(v) => setParams((q) => ({ ...q, printEffects: v }))} />
      <ToggleRow
        label={t('printEDR')}
        sublabel={t('statusEDRScope')}
        on={p.extendedDynamicRange}
        disabled={edrDisabled}
        reason={edrReason}
        onChange={(v) => setParams((q) => ({ ...q, extendedDynamicRange: v }))}
      />
    </Section>
  );
}

// --------------------------------------------------------------------- Crop

function CropSection() {
  const g = useSession(toolGeometry);
  // End pointer capture and discard queued slider frames on editor changes.
  const owner = useSession(s => JSON.stringify([s.selection, s.engineSession, !!s.cropSnapshot,
    s.sidecar.params.filmEdge.active, s.sidecar.params.filmEdge.format]));
  const gateHeld = useSession((s) => edgeEffective(s.sidecar.params.filmEdge, s.gate));
  const pair = useSession((s) => s.pair);
  const native = useSession((s) => s.nativeSize);
  // Undefined until a request is filed (and in the panel tests' empty store).
  const autoLevel: AutoLevelStatus | undefined = useSession((s) => s.autoLevelStatus);
  const size = native ?? { width: 3000, height: 2000 };
  const out = native ? outputSize(g, native) : null;
  const portrait = cropIsPortrait(g, size);
  const aspectFallback = gateHeld
    ? t('canvas.filmFormat')
    : g.lockedRatio != null
      ? t('canvas.fixedRatio')
      : t('canvas.currentRatio');
  if (pair) return null;
  return (
    <Section
      id="crop"
      title={t('sectionCrop')}
      onReset={() => setGeometry(() => ({ ...g, crop: { x: 0, y: 0, width: 1, height: 1 }, angle: 0, aspect: 'original', intendedSize: null, lockedRatio: null }))}
      resetHelp={t('helpResetCrop')}
      menu={[
        { label: t('helpCropWholeFrame'), onSelect: () => setGeometry((q) => ({ ...q, crop: { x: 0, y: 0, width: 1, height: 1 }, aspect: 'original', intendedSize: null, lockedRatio: null })) },
        { label: t('helpStraightenZero'), onSelect: () => setGeometry((q) => straightened(q, 0, size)) },
      ]}
    >
      <div className="row">
        <span className="row-label">{t('cropAspect')}</span>
        <PillMenu<CropAspect>
          fill
          disabled={gateHeld}
          reason={t('canvas.theFilmFormatHoldsTheFramingRatio')}
          value={aspectCanonical(g.aspect)}
          display={g.aspect === 'free' ? aspectFallback : undefined}
          options={CROP_ASPECT_PICKER.map((a) => ({ value: a, label: a === 'original' ? t('cropAspectOriginal') : aspectLabel(a) }))}
          onChange={(a) => setGeometry((q) => withPickerAspect(q, a, size))}
          testId="crop-aspect"
        />
        <Checkbox
          on={portrait}
          disabled={gateHeld || g.lockedRatio != null || !aspectHasOrientation(g.aspect)}
          label={t('canvas.portrait')}
          onChange={() => setGeometry((q) => withAspect(q, aspectTransposed(q.aspect), size))}
        />
      </div>
      <ScrubSlider
        label={t('cropStraighten')}
        sublabel={t('leftRail.ctrlDragAHorizonOrVerticalOn')}
        key={owner}
        value={g.angle}
        range={[-45, 45]}
        snap={0.5}
        format={(v) => signed(1)(v) + '°'}
        onBeginGesture={() => beginGeometryGesture()}
        onChange={(v) => setGeometry((q) => straightened(q, v, size), { coalesce: true })}
        testId="straighten"
      />
      <button
        className="btn"
        data-testid="auto-level"
        disabled={!native || gateHeld}
        title={gateHeld ? t('leftRail.autoLevelNeedsTheFullFrameCrop') : undefined}
        onClick={() => requestAutoLevel()}
      >
        {t('leftRail.autoLevel')}
      </button>
      {autoLevel?.phase === 'pending' && (
        <div className="caption" data-testid="auto-level-status">{t('leftRail.findingAHorizon')}</div>
      )}
      {autoLevel?.phase === 'level' && (
        <div className="caption num" data-testid="auto-level-status">
          {t('leftRail.alreadyLevel') + ' · ' + Math.round(autoLevel.confidence * 100) + ' %'}
        </div>
      )}
      {autoLevel?.phase === 'done' && (
        <div className="caption num" data-testid="auto-level-status">
          {signed(1)(autoLevel.angle) + '° · ' + Math.round(autoLevel.confidence * 100) + ' %'}
        </div>
      )}
      {autoLevel?.phase === 'failed' && autoLevel.reason !== 'cancelled' && (
        <div className="caption caption-error" data-testid="auto-level-status">
          {t('leftRail.noClearHorizonFound')}
        </div>
      )}
      <div className="row">
        <span className="row-label">{t('cropRotate')}</span>
        <button className="icon-btn" title={t('leftRail.rotateLeftCtrlAlt')} onClick={() => setGeometry((q) => turned(q, -1))}>
          <RotateLeft />
        </button>
        <button className="icon-btn" title={t('leftRail.rotateRightCtrlAlt')} onClick={() => setGeometry((q) => turned(q, 1))} data-testid="rotate-right">
          <RotateRight />
        </button>
        <button className="icon-btn" title={t('leftRail.flipHorizontally')} onClick={() => setGeometry((q) => ({ ...q, flipH: !q.flipH }))}>
          <FlipH />
        </button>
        <button className="icon-btn" title={t('leftRail.flipVertically')} onClick={() => setGeometry((q) => ({ ...q, flipV: !q.flipV }))}>
          <FlipV />
        </button>
      </div>
      {out && (
        <div className="caption num" data-testid="crop-size">
          {out.width} × {out.height} · {((out.width * out.height) / 1e6).toFixed(1)} MP
        </div>
      )}
    </Section>
  );
}

// ----------------------------------------------------------------- Enlarger

function EnlargerSection() {
  const { pair, pairLayer } = useSession(useShallow((s) => ({
    pair: s.pair,
    pairLayer: s.pairLayer,
    params: s.sidecar.params,
  })));
  const p = enlargerParams(sessionStore.getState());
  const side = pair && pairLayer !== 'film' ? pairLayer : null;
  const hole = side ? pair?.[side] : null;
  return (
    <Section
      id="enlarger"
      title={t('sectionEnlarger')}
      onReset={resetEnlarger}
      resetHelp={t('helpResetEnlarger')}
    >
      {side && hole && <PillMenu label={t('leftRail.printScope')} value={hole.printScope}
        options={[{ value: 'frame', label: t('leftRail.frame2') }, { value: 'film', label: t('leftRail.film') }]}
        onChange={(v) => updatePair((p) => ({ ...p, [side]: { ...p[side]!, printScope: v } }))} />}
      <ScrubSlider
        label={t('leftRail.printBrightness')}
        sublabel={t('dateStops')}
        value={p.printBrightnessStops}
        range={[-3, 3]}
        snap={0.25}
        format={signed(2)}
        onChange={(v) => setEnlarger((q) => ({ ...q, printBrightnessStops: v }))}
        testId="enlarger-brightness"
      />
      <ScrubSlider
        label={t('leftRail.yellow')}
        sublabel={t('leftRail.blue')}
        value={p.yFilterShift}
        range={[-1, 1]}
        snap={0.05}
        format={signed(2)}
        gradient="linear-gradient(90deg,#b8a860,#8a8a8a,#6f7fb0)"
        onChange={(v) => setEnlarger((q) => ({ ...q, yFilterShift: v }))}
      />
      <ScrubSlider
        label={t('leftRail.magenta')}
        sublabel={t('leftRail.green')}
        value={p.mFilterShift}
        range={[-1, 1]}
        snap={0.05}
        format={signed(2)}
        gradient="linear-gradient(90deg,#b07cae,#8a8a8a,#7ca87c)"
        onChange={(v) => setEnlarger((q) => ({ ...q, mFilterShift: v }))}
      />
      <ScrubSlider
        label={t('enlargerPreflash')}
        sublabel="×100"
        value={p.preflashExposure * 100}
        range={[0, 3]}
        snap={0.25}
        disabled={!p.printEffects}
        reason={t('reasonPrintEffectsOff')}
        onChange={(v) => setEnlarger((q) => ({ ...q, preflashExposure: clamp(v / 100, 0, 0.03) }))}
      />
    </Section>
  );
}

void sessionStore;
