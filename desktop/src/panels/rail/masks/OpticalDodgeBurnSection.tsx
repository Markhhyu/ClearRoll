// OpticalDodgeBurnSection.tsx — print-side optical dodge/burn (WP-3E).
//
// These layers are not a Layer 2 grade. Each one carries a WP-3C mask shape and
// one number: the paper exposure change in stops. The host applies it *between*
// the print exposure multiply and the paper's H&D curve, so a burned highlight
// rolls off on the paper's own shoulder instead of clipping in the already
// rendered pixels — which is exactly what `local[].exposure` cannot do. There is
// no contrast/saturation/temperature control here on purpose: the colour comes
// from the paper's three curves, not from a per-channel gain.
//
// The mask itself is the same shape a local grade has, and it is drawn the same
// way: the panel only decides *which* layer is being edited, and the canvas owns
// the handles (`editShapeMask` / `editBrushMask`) and the `O` coverage overlay.
// Both sections share `selectedMaskId`, so exactly one layer is under the cursor.
//
// A change is a re-print, not a cheap Layer 2 redraw, so the EV slider keeps its
// drag in local state and commits once on release (`onCommit`), the way the
// design froze it. Shape sliders follow the local-mask idiom (`onChange` writes
// the live tier, `onCommit` settles the full frame).

import { useState } from 'react';
import { withDodgeBurn, type Adjustments } from '@shared/adjustments';
import {
  brushSliderToRadius,
  clampDodgeBurnLayer,
  createDodgeBurnLayer,
  DODGE_BURN_EV_RANGE,
  DODGE_BURN_MAX_LAYERS,
  formatBrushRadius,
  parseBrushRadiusToSlider,
  radiusToBrushSlider,
  type DodgeBurnLayer,
  type LocalMaskKind,
} from '@shared/localAdjust';
import { legacyProcessVersions, renderProcessVersion } from '@shared/sidecar';
import { PillMenu, ScrubSlider, Section, ToggleRow, signed } from '../../../controls/controls';
import { t } from '../../../i18n';
import { OPTICAL_DODGE_BURN_CAPABILITY } from '../../../state/masks';
import {
  commitAdjustments,
  editBrushMask,
  editShapeMask,
  selectLocalMask,
  setAdjustments,
  setDodgeBrushErase,
  setMaskOverlayMode,
  shownAdjustments,
  toggleMaskOverlay,
  undoBoundary,
  useSession,
} from '../../../state/session';

const pct = (v: number) => `${Math.round(v * 100)}%`;

function kindLabel(layer: DodgeBurnLayer): string {
  if (layer.kind === 'radial') return t('masksAndFrameTab.radial');
  if (layer.kind === 'subject') return layer.invert === true ? t('masksAndFrameTab.background') : t('masksAndFrameTab.subject');
  if (layer.kind === 'brush') return t('masksAndFrameTab.brush');
  return t('masksAndFrameTab.linear');
}

function layerLabel(layer: DodgeBurnLayer, index: number): string {
  return layer.name?.trim() ? layer.name.trim() : `${kindLabel(layer)} ${index + 1}`;
}

/** "Burns +2.00 EV" / "Dodges −1.00 EV" / "No exposure change". */
function directionText(ev: number): string {
  const magnitude = Math.abs(ev).toFixed(2);
  if (ev > 0) return t('opticalDodgeBurn.burnStops', { value: magnitude });
  if (ev < 0) return t('opticalDodgeBurn.dodgeStops', { value: magnitude });
  return t('opticalDodgeBurn.noExposureChange');
}

const withLayer = (a: Adjustments, id: string, patch: Partial<DodgeBurnLayer>): Adjustments =>
  withDodgeBurn(
    a,
    (a.dodgeBurn ?? []).map((layer) => (layer.id === id ? clampDodgeBurnLayer({ ...layer, ...patch }) : layer)),
  );

export function OpticalDodgeBurnSection() {
  const adjustments = useSession(shownAdjustments);
  const layers = adjustments.dodgeBurn ?? [];
  const pair = useSession((s) => !!s.pair);
  const canEdit = useSession((s) => !!s.selection && !s.batchExporting && (!s.pair || s.pairLayer === 'film'));
  // PV1 renders encoded pixels and never sees this stage, so the section is not
  // offered there; an old host that does not advertise the capability is told
  // apart by `view_options` and gets a disabled section that keeps the data.
  const linearPipeline = useSession((s) => renderProcessVersion(s.sidecar, s.hello?.process_versions ?? legacyProcessVersions) >= 2);
  const supported = useSession((s) => s.hello?.view_options?.includes(OPTICAL_DODGE_BURN_CAPABILITY) === true);
  // `no_film` prints nothing: the decode goes straight to the frame, so there is
  // no paper exposure to dodge or burn.
  const noFilm = useSession((s) => s.sidecar.noFilm);
  // Shape handles and brush painting are the canvas's, gated exactly like the
  // local-mask section's, and the O overlay needs the host's `mask_preview`.
  const overlaySupported = useSession((s) => s.hello?.methods?.includes('mask_preview'));
  const activeMask = useSession((s) => s.shapeMaskId);
  const activeBrush = useSession((s) => s.brushMaskId);
  const overlay = useSession((s) => s.maskOverlay);
  const overlayMode = useSession((s) => s.maskOverlayMode);
  const eraseMode = useSession((s) => s.dodgeBrushErase);
  // One selection shared with the local-mask section, so the canvas can never
  // draw handles for two layers at once.
  const selectedId = useSession((s) => s.selectedMaskId);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [draftName, setDraftName] = useState('');
  // The EV drag lives here, not in the sidecar: a print per slider step would
  // queue renders behind the pointer. One commit per gesture instead.
  const [evDraft, setEvDraft] = useState<{ id: string; value: number } | null>(null);

  const selected = layers.find((layer) => layer.id === selectedId) ?? layers[0];
  const full = layers.length >= DODGE_BURN_MAX_LAYERS;
  const bypassed = noFilm || !supported;
  const disabledReason = noFilm ? t('latitudeSection.filmSimulationIsBypassed') : t('opticalDodgeBurn.hostUnsupported');

  // A half-frame pair prints through the lab's paired table, which replaces the
  // paper path this stage lives in. Nothing is offered, and nothing is written.
  if (!linearPipeline || pair) return null;
  // Without the capability, or with the film bypassed, only an existing list is
  // worth showing (so it can be cleared); an empty one would be a dead section.
  if (bypassed && layers.length === 0) return null;

  const update = (patch: Partial<DodgeBurnLayer>) => {
    if (!selected) return;
    setAdjustments((a) => withLayer(a, selected.id, patch), { full: false });
  };
  // Brush size/softness and the Add/Subtract mode change the *next* stroke, not
  // the rendered mask, so they neither re-render nor mint a new undo step.
  const updateTool = (patch: Partial<DodgeBurnLayer>) => {
    if (!selected) return;
    setAdjustments((a) => withLayer(a, selected.id, patch), { coalesce: true, render: false });
  };
  /** Focus a layer on the canvas: the shared selection plus the right tool. */
  const select = (layer: DodgeBurnLayer) => {
    selectLocalMask(layer.id);
    editShapeMask((layer.kind === 'radial' || layer.kind === 'linear') && canEdit ? layer.id : null);
    editBrushMask(layer.kind === 'brush' && canEdit ? layer.id : null);
  };
  // The eye is a discrete edit: its own undo step, and the pixels really change.
  const toggle = (layer: DodgeBurnLayer) => {
    undoBoundary();
    setAdjustments((a) => withLayer(a, layer.id, { enabled: layer.enabled === false }));
    commitAdjustments();
  };
  const add = (kind: LocalMaskKind, invert = false) => {
    if (full) return;
    const layer = createDodgeBurnLayer(kind);
    // Shape defaults follow the local-mask section so one drawn mask size means
    // the same region in both panels.
    if (kind === 'radial') Object.assign(layer, { radius: 0.13, radiusY: 0.2, feather: 0.9 });
    if (kind === 'subject') Object.assign(layer, { feather: 0.05 });
    if (kind === 'brush') Object.assign(layer, { radius: 0.03, feather: 0.5, strokes: [] });
    if (invert) layer.invert = true;
    setEvDraft(null);
    // A brand-new layer has no exposure change yet, so it must not ask the host
    // for a print of its own; the EV commit does that.
    setAdjustments((a) => withDodgeBurn(a, [...(a.dodgeBurn ?? []), layer]), { full: false });
    select(layer);
  };
  const remove = (id: string) => {
    undoBoundary();
    setAdjustments((a) => withDodgeBurn(a, (a.dodgeBurn ?? []).filter((layer) => layer.id !== id)));
    if (activeMask === id) editShapeMask(null);
    if (activeBrush === id) editBrushMask(null);
    if (selectedId === id) selectLocalMask(null);
    commitAdjustments();
  };
  const startRename = (layer: DodgeBurnLayer) => {
    setRenaming(layer.id);
    setDraftName(layer.name ?? '');
  };
  const commitRename = () => {
    if (!renaming) return;
    const name = draftName.trim().slice(0, 64);
    undoBoundary();
    // A name changes no pixel: strip it from the layer when cleared, and save
    // without asking the host for a frame.
    setAdjustments((a) => withDodgeBurn(a, (a.dodgeBurn ?? []).map((layer) => {
      if (layer.id !== renaming) return layer;
      const { name: _previous, ...rest } = layer;
      return name ? clampDodgeBurnLayer({ ...rest, name }) : rest;
    })), { render: false });
    setRenaming(null);
    setDraftName('');
  };
  const shownEv = selected && evDraft?.id === selected.id ? evDraft.value : selected?.ev ?? 0;
  /** Paint or refine: focus the brush overlay on this layer, Add or Subtract. */
  const paint = (erase: boolean) => {
    if (!selected) return;
    setDodgeBrushErase(erase);
    if (activeBrush !== selected.id && canEdit) editBrushMask(selected.id);
  };

  return (
    <Section
      id="opticalDodgeBurn"
      title={t('opticalDodgeBurn.title')}
      help={t('opticalDodgeBurn.help')}
      onReset={() => {
        editShapeMask(null);
        editBrushMask(null);
        selectLocalMask(null);
        setAdjustments((a) => withDodgeBurn(a, []));
      }}
      resetHelp={t('opticalDodgeBurn.removeAll')}
      resetEnabled={layers.length > 0}
    >
      {!supported && (
        <p className="caption" data-testid="dodge-burn-unsupported">{t('opticalDodgeBurn.hostUnsupported')}</p>
      )}
      {noFilm && (
        <p className="caption" data-testid="dodge-burn-bypassed">{t('latitudeSection.filmSimulationIsBypassed')}</p>
      )}
      <p className="caption">{t('opticalDodgeBurn.printSideHint')}</p>
      <div className="local-add-row">
        {(['linear', 'radial'] as const).map((kind) => (
          <button key={kind} className="btn" data-testid={'dodge-burn-add-' + kind} disabled={bypassed || full}
            title={bypassed ? disabledReason : undefined} onClick={() => add(kind)}>
            {kind === 'linear' ? t('masksAndFrameTab.linearGradient') : t('masksAndFrameTab.radialMask')}
          </button>
        ))}
        <button className="btn" data-testid="dodge-burn-add-brush" disabled={bypassed || full}
          title={bypassed ? disabledReason : undefined} onClick={() => add('brush')}>
          {t('masksAndFrameTab.brush2')}
        </button>
      </div>
      <div className="local-add-row">
        <button className="btn" data-testid="dodge-burn-add-subject" disabled={bypassed || full}
          title={bypassed ? disabledReason : undefined} onClick={() => add('subject')}>
          {t('masksAndFrameTab.subjectMask')}
        </button>
        <button className="btn" data-testid="dodge-burn-add-background" disabled={bypassed || full}
          title={bypassed ? disabledReason : undefined} onClick={() => add('subject', true)}>
          {t('masksAndFrameTab.backgroundMask')}
        </button>
      </div>
      {layers.length > 0 && (
        <>
          <div className="local-list" data-testid="dodge-burn-list">
            {layers.map((layer, index) => (
              <span className="local-chip-row" key={layer.id}>
                <button
                  className={'local-chip' + (layer.id === selectedId ? ' is-active' : '')}
                  data-testid={'dodge-burn-layer-' + index}
                  data-hidden={layer.enabled === false ? 'true' : undefined}
                  onClick={() => { setEvDraft(null); select(layer); }}
                >
                  <span
                    className="local-chip-eye"
                    data-testid={'dodge-burn-enabled-' + index}
                    role="checkbox"
                    aria-checked={layer.enabled !== false}
                    title={layer.enabled === false ? t('masksAndFrameTab.showThisMask') : t('masksAndFrameTab.hideThisMask')}
                    onClick={(e) => { e.stopPropagation(); toggle(layer); }}
                  >{layer.enabled === false ? '◌' : '●'}</span>
                  <span className="local-chip-label" title={t('masksAndFrameTab.doubleClickToRename')}
                    onDoubleClick={(e) => { e.stopPropagation(); startRename(layer); }}>
                    {layerLabel(layer, index)}
                  </span>
                  <span className="local-chip-label" data-testid={'dodge-burn-ev-' + index}>{signed(2)(layer.ev)}</span>
                  <span
                    className="local-chip-remove"
                    title={t('opticalDodgeBurn.removeLayer')}
                    data-testid={'dodge-burn-remove-' + index}
                    onClick={(e) => { e.stopPropagation(); remove(layer.id); }}
                  >✕</span>
                </button>
                {renaming === layer.id && (
                  <input
                    className="text-input"
                    data-testid={'dodge-burn-name-' + index}
                    aria-label={t('masksAndFrameTab.maskName')}
                    autoFocus
                    value={draftName}
                    placeholder={layerLabel(layer, index)}
                    onChange={(e) => setDraftName(e.target.value)}
                    onBlur={commitRename}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') commitRename();
                      else if (e.key === 'Escape') { setRenaming(null); setDraftName(''); }
                    }}
                  />
                )}
              </span>
            ))}
          </div>
          {/* Without the capability the layer can still be selected, renamed and
              removed — the data is the user's — but nothing pretends to render. */}
          {selected && !bypassed && (
            <>
              {overlaySupported && (
                <div className="local-add-row">
                  <button type="button" className="btn" data-testid="dodge-burn-mask-overlay-toggle"
                    aria-pressed={overlay} disabled={!canEdit} onClick={toggleMaskOverlay} title="O">
                    {t('masksAndFrameTab.maskOverlay')}
                  </button>
                  {overlay && (
                    <PillMenu<'red' | 'alpha'> value={overlayMode} onChange={setMaskOverlayMode}
                      options={[
                        { value: 'red', label: t('masksAndFrameTab.redOverlay') },
                        { value: 'alpha', label: t('masksAndFrameTab.alpha') },
                      ]}
                      testId="dodge-burn-mask-overlay-mode" />
                  )}
                </div>
              )}
              {(selected.kind === 'radial' || selected.kind === 'linear') && canEdit && (
                <button type="button" className="btn" data-testid="dodge-burn-place"
                  aria-pressed={activeMask === selected.id}
                  onClick={() => editShapeMask(activeMask === selected.id ? null : selected.id)}>
                  {activeMask === selected.id ? t('masksAndFrameTab.donePlacing') : t('masksAndFrameTab.placeOnPhoto')}
                </button>
              )}
              {selected.kind === 'brush' && (
                <>
                  <button type="button" className="btn" data-testid="dodge-burn-brush-place"
                    aria-pressed={activeBrush === selected.id} disabled={!canEdit}
                    onClick={() => editBrushMask(activeBrush === selected.id ? null : selected.id)}>
                    {activeBrush === selected.id ? t('masksAndFrameTab.donePainting') : t('masksAndFrameTab.paintOnPhoto')}
                  </button>
                  <ScrubSlider
                    label={t('retouchSection.brushSize')}
                    value={radiusToBrushSlider(selected.radius)}
                    range={[0, 1]}
                    zero={radiusToBrushSlider(0.03)}
                    snap={0.02}
                    format={(value) => formatBrushRadius(brushSliderToRadius(value))}
                    parse={parseBrushRadiusToSlider}
                    onChange={(value) => updateTool({ radius: brushSliderToRadius(value) })}
                    testId="dodge-burn-brush-size"
                  />
                  <ScrubSlider label={t('masksAndFrameTab.brushSoftness')} value={selected.feather} range={[0.05, 1]}
                    snap={0.05} format={pct} onChange={(value) => updateTool({ feather: value })}
                    testId="dodge-burn-brush-softness" />
                  <div className="local-add-row">
                    <button type="button" className={'btn' + (!eraseMode ? ' is-active' : '')}
                      data-testid="dodge-burn-brush-add" aria-pressed={!eraseMode} disabled={!canEdit}
                      onClick={() => paint(false)}>
                      {t('masksAndFrameTab.add')}
                    </button>
                    <button type="button" className={'btn' + (eraseMode ? ' is-active' : '')}
                      data-testid="dodge-burn-brush-erase" aria-pressed={eraseMode} disabled={!canEdit}
                      onClick={() => paint(true)}>
                      {t('masksAndFrameTab.subtract')}
                    </button>
                  </div>
                  {(selected.strokes?.length ?? 0) > 0 && (
                    <div className="local-add-row">
                      <button type="button" className="btn" data-testid="dodge-burn-brush-undo-stroke"
                        onClick={() => { update({ strokes: (selected.strokes ?? []).slice(0, -1) }); commitAdjustments(); }}>
                        {t('masksAndFrameTab.undoStroke', { value: selected.strokes?.length ?? 0 })}
                      </button>
                      <button type="button" className="btn" data-testid="dodge-burn-brush-clear-strokes"
                        onClick={() => { update({ strokes: [] }); commitAdjustments(); }}>
                        {t('masksAndFrameTab.clearRefinements')}
                      </button>
                    </div>
                  )}
                </>
              )}
              {selected.kind === 'subject' && (
                <>
                  <button type="button" className="btn" data-testid="dodge-burn-subject-refine"
                    aria-pressed={activeBrush === selected.id} disabled={!canEdit}
                    onClick={() => editBrushMask(activeBrush === selected.id ? null : selected.id)}>
                    {activeBrush === selected.id ? t('masksAndFrameTab.doneRefining') : t('masksAndFrameTab.refineWithBrush')}
                  </button>
                  {(activeBrush === selected.id || (selected.strokes?.length ?? 0) > 0) && (
                    <div className="local-add-row">
                      <button type="button" className={'btn' + (!eraseMode ? ' is-active' : '')}
                        data-testid="dodge-burn-subject-add" aria-pressed={!eraseMode} disabled={!canEdit}
                        onClick={() => paint(false)}>
                        {t('masksAndFrameTab.add')}
                      </button>
                      <button type="button" className={'btn' + (eraseMode ? ' is-active' : '')}
                        data-testid="dodge-burn-subject-erase" aria-pressed={eraseMode} disabled={!canEdit}
                        onClick={() => paint(true)}>
                        {t('masksAndFrameTab.subtract')}
                      </button>
                    </div>
                  )}
                </>
              )}
              <ScrubSlider
                label={t('opticalDodgeBurn.ev')}
                value={shownEv}
                range={DODGE_BURN_EV_RANGE}
                zero={0}
                snap={0.05}
                format={signed(2)}
                disabled={!canEdit}
                onChange={(v) => setEvDraft({ id: selected.id, value: v })}
                onCommit={(v) => {
                  setEvDraft(null);
                  // The slider already pushed the pre-gesture snapshot on
                  // pointer-down (or on the typed value); a second boundary here
                  // would leave an identical undo step behind.
                  setAdjustments((a) => withLayer(a, selected.id, { ev: v }));
                  commitAdjustments();
                }}
                testId="dodge-burn-ev"
              />
              <p className="caption" data-testid="dodge-burn-direction">{directionText(selected.ev)}</p>
              <ToggleRow label={t('masksAndFrameTab.invertMask')} on={selected.invert === true}
                onChange={(on) => { update({ invert: on }); commitAdjustments(); }} testId="dodge-burn-invert" />
              {selected.kind === 'radial' && (
                <>
                  <ScrubSlider label={t('masksAndFrameTab.centreX')} value={selected.cx} range={[-0.2, 1.2]} snap={0.01}
                    format={pct} onChange={(v) => update({ cx: v })} onCommit={commitAdjustments} testId="dodge-burn-cx" />
                  <ScrubSlider label={t('masksAndFrameTab.centreY')} value={selected.cy} range={[-0.2, 1.2]} snap={0.01}
                    format={pct} onChange={(v) => update({ cy: v })} onCommit={commitAdjustments} testId="dodge-burn-cy" />
                  <ScrubSlider
                    label={selected.radiusY === undefined ? t('maskRadius') : t('masksAndFrameTab.horizontalRadius')}
                    value={selected.radius * 100} range={[2, 200]} snap={1} format={(v) => `${Math.round(v)}%`}
                    onChange={(v) => update({ radius: v / 100 })} onCommit={commitAdjustments} testId="dodge-burn-radius"
                  />
                  {selected.radiusY !== undefined && (
                    <ScrubSlider label={t('masksAndFrameTab.verticalRadius')} value={selected.radiusY * 100}
                      range={[2, 200]} snap={1} format={(v) => `${Math.round(v)}%`}
                      onChange={(v) => update({ radiusY: v / 100 })} onCommit={commitAdjustments} testId="dodge-burn-radius-y" />
                  )}
                  <ScrubSlider label={t('masksAndFrameTab.rotation')} value={selected.angle ?? 0} range={[-180, 180]}
                    zero={0} snap={1} format={(v) => `${Math.round(v)}°`}
                    onChange={(v) => update({ angle: v })} onCommit={commitAdjustments} testId="dodge-burn-angle" />
                </>
              )}
              {selected.kind === 'linear' && (
                <>
                  <ScrubSlider label={t('masksAndFrameTab.startX')} value={selected.x0} range={[-0.2, 1.2]} snap={0.01}
                    format={pct} onChange={(v) => update({ x0: v })} onCommit={commitAdjustments} testId="dodge-burn-x0" />
                  <ScrubSlider label={t('masksAndFrameTab.startY')} value={selected.y0} range={[-0.2, 1.2]} snap={0.01}
                    format={pct} onChange={(v) => update({ y0: v })} onCommit={commitAdjustments} testId="dodge-burn-y0" />
                  <ScrubSlider label={t('masksAndFrameTab.endX')} value={selected.x1} range={[-0.2, 1.2]} snap={0.01}
                    format={pct} onChange={(v) => update({ x1: v })} onCommit={commitAdjustments} testId="dodge-burn-x1" />
                  <ScrubSlider label={t('masksAndFrameTab.endY')} value={selected.y1} range={[-0.2, 1.2]} snap={0.01}
                    format={pct} onChange={(v) => update({ y1: v })} onCommit={commitAdjustments} testId="dodge-burn-y1" />
                </>
              )}
              {selected.kind === 'linear' || selected.kind === 'radial' || selected.kind === 'subject' ? (
                <ScrubSlider label={t('masksAndFrameTab.feather')} value={selected.feather * 100} range={[0, 100]}
                  snap={5} format={(v) => `${Math.round(v)}%`}
                  onChange={(v) => update({ feather: v / 100 })} onCommit={commitAdjustments} testId="dodge-burn-feather" />
              ) : null}
            </>
          )}
        </>
      )}
    </Section>
  );
}
