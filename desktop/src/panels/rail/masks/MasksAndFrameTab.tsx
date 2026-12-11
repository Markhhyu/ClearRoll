import { useEffect, useState } from 'react';
import { PillMenu, ScrubSlider, Section, ToggleRow, signed, useSectionState } from '../../../controls/controls';
import { HelpTip } from '../../../controls/HelpTip';
import { INSTANT_PAPER_GROUPS, instantFrameFamily } from '@shared/instantFrame';
import { legacyProcessVersions, renderProcessVersion } from '@shared/sidecar';
import { createMaskComponent, type LocalMaskComponent, type MaskCombine } from '@shared/localAdjust';
import { usePaperStyles } from '../../../state/borders';
import { tz } from '../../../i18n';
import {
  commitAdjustments,
  editShapeMask,
  undoBoundary,
  editBrushMask,
  selectLocalMask,
  setMaskOverlayMode,
  toggleMaskOverlay,
  shownAdjustments,
  setAdjustments,
  setFrameBorder,
  setFrameInstant,
  setPages,
  useFrameInstant,
  useSession,
} from '../../../state/session';
import { settingsStore, useSettings } from '../../../state/settings';
import { InstantCaptionEditor } from '../../InstantCaptionEditor';
import { InstantPrintFit } from '../../InstantPrintFit';
import {
  brushSliderToRadius,
  createLocalAdjustment,
  formatBrushRadius,
  LOCAL_GRADE_RANGE,
  parseBrushRadiusToSlider,
  radiusToBrushSlider,
  type LocalAdjustment,
  type LocalMaskKind,
} from '@shared/localAdjust';
import { edgeEffective } from '@shared/filmEdge';

export function MasksAndFrameTab() {
  return (
    <>
      <LocalAdjustmentsSection />
      <InstantCardSection />
    </>
  );
}

function localLayerLabel(layer: LocalAdjustment, index: number): string {
  const name =
    layer.kind === 'radial'
      ? tz('Radial', '径向')
      : layer.kind === 'subject'
        ? layer.invert
          ? tz('Background', '背景')
          : tz('Subject', '主体')
        : layer.kind === 'brush'
          ? tz('Brush', '笔刷')
          : tz('Linear', '线性');
  return layer.name?.trim() ? layer.name.trim() : `${name} ${index + 1}`;
}

function LocalAdjustmentsSection() {
  const adjustments = useSession((s) => shownAdjustments(s));
  const layers = adjustments.local ?? [];
  const activeMask = useSession((s) => s.shapeMaskId);
  const activeBrush = useSession((s) => s.brushMaskId);
  const pair = useSession((s) => !!s.pair);
  const modelInstalled = useSession((s) => s.segmentationModelInstalled);
  const subjectDetecting = useSession((s) => s.subjectDetecting);
  const canPlace = useSession((s) => !!s.selection && !!s.engineSession && !s.batchExporting && (!s.pair || s.pairLayer === 'film'));
  const { collapsed } = useSectionState('local');
  useEffect(() => () => { editShapeMask(null); editBrushMask(null); }, [collapsed, canPlace]);
  const selectedId = useSession((s) => s.selectedMaskId);
  const overlaySupported = useSession((s) => s.hello?.methods?.includes('mask_preview'));
  const overlay = useSession((s) => s.maskOverlay);
  const overlayMode = useSession((s) => s.maskOverlayMode);
  // Opacity, monochrome and the range restrictions live in the PV2
  // single-source shader; an encoded (PV1) render keeps its previous pixels and
  // ignores them, so the panel does not offer them there.
  const linearPipeline = useSession((s) => renderProcessVersion(s.sidecar, s.hello?.process_versions ?? legacyProcessVersions) >= 2);
  const selected = layers.find((l) => l.id === selectedId) ?? layers[0];

  const update = (patch: Partial<LocalAdjustment>) => {
    if (!selected) return;
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === selected.id ? { ...l, ...patch } : l)),
    }), { full: false });
  };
  // The eye is a full edit (the pixels change) but it targets one layer. It is
  // a discrete action, not a slider drag, so it gets its own undo entry instead
  // of coalescing into the edit that happened in the previous 500 ms.
  const toggleLayer = (layer: LocalAdjustment) => {
    undoBoundary();
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === layer.id ? { ...l, enabled: l.enabled === false } : l)),
    }));
    commitAdjustments();
  };
  // Boolean components fold extra shapes into the selected mask.
  const addComponent = (op: MaskCombine) => {
    if (!selected) return;
    const components = [...(selected.components ?? [])];
    if (components.length >= 4) return;
    components.push(createMaskComponent('radial', op));
    undoBoundary();
    update({ components });
  };
  const updateComponent = (index: number, patch: Partial<LocalMaskComponent>) => {
    if (!selected) return;
    const components = (selected.components ?? []).map((component, i) => (i === index ? { ...component, ...patch } : component));
    update({ components });
  };
  const removeComponent = (index: number) => {
    if (!selected) return;
    const components = (selected.components ?? []).filter((_, i) => i !== index);
    undoBoundary();
    update({ components: components.length > 0 ? components : undefined });
  };  const [renaming, setRenaming] = useState<string | null>(null);
  const [draftName, setDraftName] = useState('');
  const startRename = (layer: LocalAdjustment) => {
    setRenaming(layer.id);
    setDraftName(layer.name ?? '');
  };
  const commitRename = () => {
    if (!renaming) return;
    const name = draftName.trim().slice(0, 64);
    undoBoundary();
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === renaming ? (name ? { ...l, name } : { ...l, name: undefined }) : l)),
    }), { render: false });
    setRenaming(null);
    setDraftName('');
  };
  // UI-only brush tool settings (size/softness/add-erase mode) change future
  // strokes without altering rendered pixels: skip GPU renders completely.
  const updateTool = (patch: Partial<LocalAdjustment>) => {
    if (!selected) return;
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === selected.id ? { ...l, ...patch } : l)),
    }), { coalesce: true, render: false });
  };
  // Subject/background masks are separated by the host from the finished
  // frame: they carry no client-side geometry and never drive the canvas
  // radial handle (`shapeMaskId`).
  const add = (kind: LocalMaskKind, invert = false) => {
    if (layers.length >= 16) return;
    const layer = createLocalAdjustment(kind);
    if (kind === 'radial') Object.assign(layer, { radius: 0.13, radiusY: 0.2, feather: 0.9 });
    // The host's subject edge is a short-side distance, so the radial default
    // (0.35 -> a 17.5 % soft band) would halo a cut-out. 0.05 is a crisp edge
    // that still hides the segmentation's stair-stepping.
    if (kind === 'subject') Object.assign(layer, { feather: 0.05, brushRadius: 0.015 });
    if (kind === 'brush') Object.assign(layer, { radius: 0.03, feather: 0.5, strokes: [] });
    if (invert) layer.invert = true;
    // A brand-new subject/background mask has zero grade: keep its initial
    // segmentation on the live tier instead of triggering an extra full render.
    setAdjustments((a) => ({ ...a, local: [...(a.local ?? []), layer] }), kind === 'subject' ? { full: false } : undefined);
    selectLocalMask(layer.id);
    editShapeMask((kind === 'radial' || kind === 'linear') && canPlace ? layer.id : null);
    editBrushMask(kind === 'brush' && canPlace ? layer.id : null);
  };
  const remove = (id: string) => {
    setAdjustments((a) => ({ ...a, local: (a.local ?? []).filter((l) => l.id !== id) }));
    if (activeMask === id) editShapeMask(null);
    if (activeBrush === id) editBrushMask(null);
    if (selectedId === id) selectLocalMask(null);
  };

  const pct = (v: number) => `${Math.round(v * 100)}%`;

  return (
    <Section
      id="local"
      title={tz('Local Adjustments · Masks', '局部调整 · 蒙版')}
      help={tz(
        'Local adjustments are masked grades applied after printing and never alter film or paper curves. Masks are placed in the cropped frame.',
        '局部调整在印片完成后施加于蒙版区域，不改变负片与相纸曲线。蒙版基于裁剪后的成片定位，调整裁剪会同步移动蒙版。',
      )}
      onReset={() => { editShapeMask(null); editBrushMask(null); setAdjustments((a) => ({ ...a, local: [] })); }}
      resetHelp={tz('Remove all local adjustments', '移除全部局部调整')}
      resetEnabled={layers.length > 0}
    >
      <div className="local-add-row">
        <button className="btn" disabled={layers.length >= 16} data-testid="local-add-linear" onClick={() => add('linear')}>{tz('+ Linear gradient', '＋线性渐变')}</button>
        <button className="btn" disabled={layers.length >= 16} data-testid="local-add-radial" onClick={() => add('radial')}>{tz('+ Radial mask', '＋径向蒙版')}</button>
        <button className="btn" disabled={layers.length >= 16 || pair} data-testid="local-add-brush" onClick={() => add('brush')}>{tz('+ Brush', '＋笔刷')}</button>
      </div>
      <div className="local-add-row">
        <button className="btn" disabled={layers.length >= 16 || pair} data-testid="local-add-subject" title={pair ? tz('Unavailable for a half-frame pair', '半格拼接不适用') : undefined} onClick={() => add('subject')}>{tz('+ Subject mask', '＋主体蒙版')}</button>
        <button className="btn" disabled={layers.length >= 16 || pair} data-testid="local-add-background" title={pair ? tz('Unavailable for a half-frame pair', '半格拼接不适用') : undefined} onClick={() => add('subject', true)}>{tz('+ Background mask', '＋背景蒙版')}</button>
      </div>
      {!pair && !modelInstalled && (
        <div className="inline-action-tip" style={{ marginBottom: 6 }}>
          <button
            className="btn"
            data-testid="local-install-model-pack"
            onClick={() => {
              settingsStore.getState().set('settingsPage', 'packs');
              setPages({ settingsOpen: true, packsAutoCheck: true });
            }}
          >
            {tz('Install model pack', '安装模型包')}
          </button>
          <HelpTip
            text={tz(
              'AI subject segmentation is an optional pack (~88 MB FP16); until installed, subject masks use colour separation.',
              'AI 主体分割为可选内容包（约 88 MB FP16）；安装前将使用颜色分离回退。',
            )}
          />
        </div>
      )}
      {pair && <p className="caption">{tz('Subject/background masks are unavailable for half-frame pairs.', '半格拼接不支持主体/背景蒙版。')}</p>}
      {layers.length > 0 && (
        <>
          <div className="local-list" data-testid="local-list">
            {layers.map((layer, index) => (
              <span className="local-chip-row" key={layer.id}>
                <button
                className={'local-chip' + (layer.id === selected?.id ? ' is-active' : '')}
                data-testid={'local-layer-' + index}
                data-hidden={layer.enabled === false ? 'true' : undefined}
                onClick={() => {
                  selectLocalMask(layer.id);
                  editShapeMask((layer.kind === 'radial' || layer.kind === 'linear') && canPlace ? layer.id : null);
                  editBrushMask(layer.kind === 'brush' && canPlace ? layer.id : null);
                }}
              >
                <span
                  className="local-chip-eye"
                  data-testid={'local-layer-eye-' + index}
                  role="checkbox"
                  aria-checked={layer.enabled !== false}
                  title={layer.enabled === false ? tz('Show this mask', '显示该蒙版') : tz('Hide this mask', '隐藏该蒙版')}
                  onClick={(e) => { e.stopPropagation(); toggleLayer(layer); }}
                >{layer.enabled === false ? '◌' : '●'}</span>
                <span className="local-chip-label" title={tz('Double-click to rename', '双击重命名')}
                  onDoubleClick={(e) => { e.stopPropagation(); startRename(layer); }}>
                  {localLayerLabel(layer, index)}
                </span>
                <span
                  className="local-chip-remove"
                  title={tz('Remove', '移除')}
                  onClick={(e) => { e.stopPropagation(); remove(layer.id); }}
                >✕</span>
                </button>
                {renaming === layer.id && (
                  <input
                    className="text-input"
                    data-testid={'local-rename-' + index}
                    aria-label={tz('Mask name', '蒙版名称')}
                    autoFocus
                    value={draftName}
                    placeholder={localLayerLabel(layer, index)}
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
          {selected && (
            <>
              {overlaySupported && (
                <div className="local-add-row">
                  <button type="button" className="btn" data-testid="local-mask-overlay-toggle" aria-pressed={overlay}
                    disabled={!canPlace} onClick={toggleMaskOverlay} title="O">
                    {tz('Mask overlay', '蒙版叠加')}
                  </button>
                  {overlay && <PillMenu<'red' | 'alpha'> value={overlayMode} onChange={setMaskOverlayMode}
                    options={[{ value: 'red', label: tz('Red overlay', '红色叠加') }, { value: 'alpha', label: tz('Alpha', '黑白蒙版') }]}
                    testId="local-mask-overlay-mode" />}
                </div>
              )}
              {(selected.kind === 'radial' || selected.kind === 'linear') && canPlace && (
                <button type="button" className="btn" data-testid="local-place" aria-pressed={activeMask === selected.id}
                  onClick={() => editShapeMask(activeMask === selected.id ? null : selected.id)}>
                  {activeMask === selected.id ? tz('Done placing', '完成定位') : tz('Place on photo', '在照片上定位')}
                </button>
              )}
              {selected.kind === 'subject' && (
                <>
                  {subjectDetecting && (
                    <p className="caption" data-testid="local-subject-detecting">
                      {tz('Detecting subject…', '正在识别主体…')}
                    </p>
                  )}
                  <button
                    type="button"
                    className="btn"
                    data-testid="local-subject-refine"
                    aria-pressed={activeBrush === selected.id}
                    disabled={!canPlace}
                    onClick={() => editBrushMask(activeBrush === selected.id ? null : selected.id)}
                  >
                    {activeBrush === selected.id
                      ? tz('Done refining', '完成修边')
                      : tz('Refine with brush', '笔刷增减修边')}
                  </button>
                  {(activeBrush === selected.id || (selected.strokes?.length ?? 0) > 0) && (
                    <>
                      <div className="local-add-row">
                        <button
                          type="button"
                          className={'btn' + (!selected.brushErase ? ' is-active' : '')}
                          data-testid="local-subject-add"
                          aria-pressed={!selected.brushErase}
                          disabled={!canPlace}
                          onClick={() => {
                            updateTool({ brushErase: false });
                            if (activeBrush !== selected.id && canPlace) editBrushMask(selected.id);
                          }}
                        >
                          {tz('+ Add', '＋补画')}
                        </button>
                        <button
                          type="button"
                          className={'btn' + (selected.brushErase ? ' is-active' : '')}
                          data-testid="local-subject-erase"
                          aria-pressed={!!selected.brushErase}
                          disabled={!canPlace}
                          onClick={() => {
                            updateTool({ brushErase: true });
                            if (activeBrush !== selected.id && canPlace) editBrushMask(selected.id);
                          }}
                        >
                          {tz('- Subtract', '－擦除')}
                        </button>
                      </div>
                      <ScrubSlider
                        label={tz('Brush size', '笔刷大小')}
                        value={radiusToBrushSlider(selected.brushRadius ?? 0.015)}
                        range={[0, 1]}
                        zero={radiusToBrushSlider(0.015)}
                        snap={0.02}
                        format={(t) => formatBrushRadius(brushSliderToRadius(t))}
                        parse={parseBrushRadiusToSlider}
                        onChange={(t) => updateTool({ brushRadius: brushSliderToRadius(t) })}
                        testId="local-subject-brush-size"
                      />
                      <ScrubSlider
                        label={tz('Brush softness', '笔刷柔度')}
                        value={selected.brushFeather ?? 0.5}
                        range={[0.05, 1]}
                        snap={0.05}
                        format={pct}
                        onChange={(v) => updateTool({ brushFeather: v })}
                        testId="local-subject-brush-softness"
                      />
                      {(selected.strokes?.length ?? 0) > 0 && (
                        <div className="local-add-row">
                          <button
                            type="button"
                            className="btn"
                            data-testid="local-subject-undo-stroke"
                            onClick={() => { update({ strokes: (selected.strokes ?? []).slice(0, -1) }); commitAdjustments(); }}
                          >
                            {tz(`Undo stroke (${selected.strokes?.length ?? 0})`, `撤销一笔 (${selected.strokes?.length ?? 0})`)}
                          </button>
                          <button
                            type="button"
                            className="btn"
                            data-testid="local-subject-clear-strokes"
                            onClick={() => { update({ strokes: [] }); commitAdjustments(); }}
                          >
                            {tz('Clear refinements', '清除修边')}
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </>
              )}
              {selected.kind === 'brush' && (
                <>
                  <button type="button" className="btn" data-testid="local-brush-place" aria-pressed={activeBrush === selected.id}
                    disabled={!canPlace}
                    onClick={() => editBrushMask(activeBrush === selected.id ? null : selected.id)}>
                    {activeBrush === selected.id ? tz('Done painting', '完成绘制') : tz('Paint on photo', '在照片上绘制')}
                  </button>
                  <ScrubSlider
                    label={tz('Brush size', '笔刷大小')}
                    value={radiusToBrushSlider(selected.radius)}
                    range={[0, 1]}
                    zero={radiusToBrushSlider(0.03)}
                    snap={0.02}
                    format={(t) => formatBrushRadius(brushSliderToRadius(t))}
                    parse={parseBrushRadiusToSlider}
                    onChange={(t) => updateTool({ radius: brushSliderToRadius(t) })}
                  />
                  <ScrubSlider label={tz('Brush softness', '笔刷柔度')} value={selected.feather} range={[0.05, 1]} snap={0.05} format={pct} onChange={(v) => updateTool({ feather: v })} />
                  <ToggleRow on={selected.brushErase === true} label={tz('Erase', '擦除')}
                    onChange={(on) => updateTool({ brushErase: on })} testId="local-brush-erase" />
                </>
              )}
              <ScrubSlider
                label={tz('Exposure', '曝光')}
                value={selected.exposure}
                range={LOCAL_GRADE_RANGE.exposure}
                snap={0.05}
                format={signed(2)}
                onChange={(v) => update({ exposure: v })}
                onCommit={commitAdjustments}
                testId="local-exposure"
              />
              <ScrubSlider label={tz('Contrast', '对比度')} value={selected.contrast} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ contrast: v })} onCommit={commitAdjustments} testId="local-contrast" />
              <ScrubSlider label={tz('Highlights', '高光')} value={selected.highlights} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ highlights: v })} onCommit={commitAdjustments} testId="local-highlights" />
              <ScrubSlider label={tz('Shadows', '阴影')} value={selected.shadows} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ shadows: v })} onCommit={commitAdjustments} testId="local-shadows" />
              <ScrubSlider label={tz('Saturation', '饱和度')} value={selected.saturation} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ saturation: v })} onCommit={commitAdjustments} testId="local-saturation" />
              <ScrubSlider label={tz('Temperature', '色温')} value={selected.temperature} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#5d7de8,#bbb,#e8c04e)" onChange={(v) => update({ temperature: v })} onCommit={commitAdjustments} testId="local-temperature" />
              <ScrubSlider label={tz('Tint', '色调')} value={selected.tint} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#62c462,#bbb,#d05bd0)" onChange={(v) => update({ tint: v })} onCommit={commitAdjustments} testId="local-tint" />
              {selected.kind !== 'brush' && (
                <ScrubSlider
                  label={tz('Feather', '羽化')}
                  value={selected.feather * 100}
                  range={[0, 100]}
                  snap={5}
                  format={(v) => `${Math.round(v)}%`}
                  onChange={(v) => update({ feather: v / 100 })}
                  onCommit={commitAdjustments}
                  testId="local-feather"
                />
              )}
              <ToggleRow label={tz('Invert mask', '反转蒙版')} on={selected.invert} onChange={(v) => { update({ invert: v }); commitAdjustments(); }} testId="local-invert" />
              {linearPipeline && (
                <>
                  <ScrubSlider label={tz('Mask strength', '蒙版强度')} value={(selected.opacity ?? 1) * 100} range={[0, 100]} snap={5}
                    format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ opacity: v / 100 })} onCommit={commitAdjustments} testId="local-opacity" />
                  <ScrubSlider label={tz('Clarity', '清晰度')} value={selected.clarity ?? 0} range={[-100, 100]} snap={5} format={signed(0)}
                    onChange={(v) => update({ clarity: v })} onCommit={commitAdjustments} testId="local-clarity" />
                  <ScrubSlider label={tz('Black & white', '局部黑白')} value={selected.grayscale ?? 0} range={[0, 100]} snap={5}
                    format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ grayscale: v })} onCommit={commitAdjustments} testId="local-grayscale" />
                  {/* The luma window is measured in the shader's own units:
                      log2(Y / midGrey) mapped through [-6, +4] stops. */}
                  <ScrubSlider label={tz('Luminance from', '亮度下限')} value={(selected.lumaLow ?? -0.25) * 100} range={[0, 100]} snap={5}
                    format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ lumaLow: v / 100 })} onCommit={commitAdjustments} testId="local-luma-low" />
                  <ScrubSlider label={tz('Luminance to', '亮度上限')} value={(selected.lumaHigh ?? 1.25) * 100} range={[0, 100]} snap={5}
                    format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ lumaHigh: v / 100 })} onCommit={commitAdjustments} testId="local-luma-high" />
                  <ScrubSlider label={tz('Luminance feather', '亮度过渡')} value={(selected.lumaFeather ?? 0) * 100} range={[0, 50]} snap={5}
                    format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ lumaFeather: v / 100 })} onCommit={commitAdjustments} testId="local-luma-feather" />
                  <ScrubSlider label={tz('Colour range', '颜色范围')} value={selected.colorTolerance ?? 0} range={[0, 180]} snap={5}
                    format={(v) => (v === 0 ? tz('off', '关') : `${Math.round(v)}°`)} onChange={(v) => update({ colorTolerance: v })} onCommit={commitAdjustments} testId="local-color-tolerance" />
                  <ScrubSlider label={tz('Colour hue', '颜色色相')} value={selected.colorHue ?? 0} range={[0, 360]} snap={5}
                    format={(v) => `${Math.round(v)}°`} onChange={(v) => update({ colorHue: v })} onCommit={commitAdjustments} testId="local-color-hue" />
                  <ScrubSlider label={tz('Colour saturation floor', '颜色饱和度下限')} value={(selected.colorSaturation ?? 0) * 100} range={[0, 100]} snap={5}
                    format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ colorSaturation: v / 100 })} onCommit={commitAdjustments} testId="local-color-saturation" />
                </>
              )}
              {linearPipeline && (
                <>
                  {/* Boolean components: extra shapes folded into this mask, so
                      one grade covers "the sky minus the sun". */}
                  <div className="local-add-row" data-testid="local-component-add-row">
                    {(['union', 'intersect', 'subtract'] as const).map((op) => (
                      <button key={op} type="button" className="btn" data-testid={'local-component-add-' + op}
                        onClick={() => addComponent(op)}>
                        {op === 'union' ? tz('+ Union', '＋并集') : op === 'intersect' ? tz('+ Intersect', '＋交集') : tz('+ Subtract', '＋差集')}
                      </button>
                    ))}
                  </div>
                  {(selected.components ?? []).map((component, index) => (
                    <div className="local-component" key={index} data-testid={'local-component-' + index}>
                      <div className="local-add-row">
                        <PillMenu<MaskCombine> value={component.op}
                          onChange={(op) => updateComponent(index, { op })}
                          options={[
                            { value: 'union', label: tz('Union', '并集') },
                            { value: 'intersect', label: tz('Intersect', '交集') },
                            { value: 'subtract', label: tz('Subtract', '差集') },
                          ]}
                          testId={'local-component-op-' + index} />
                        <button type="button" className="btn" data-testid={'local-component-remove-' + index}
                          onClick={() => removeComponent(index)}>✕</button>
                      </div>
                      {component.kind === 'radial' ? (
                        <>
                          <ScrubSlider label={tz('Centre X', '中心 X')} value={component.cx} range={[-0.2, 1.2]} snap={0.01} format={pct}
                            onChange={(v) => updateComponent(index, { cx: v })} onCommit={commitAdjustments} testId={'local-component-cx-' + index} />
                          <ScrubSlider label={tz('Centre Y', '中心 Y')} value={component.cy} range={[-0.2, 1.2]} snap={0.01} format={pct}
                            onChange={(v) => updateComponent(index, { cy: v })} onCommit={commitAdjustments} testId={'local-component-cy-' + index} />
                          <ScrubSlider label={tz('Radius', '半径')} value={component.radius} range={[0.02, 1.5]} snap={0.01} format={pct}
                            onChange={(v) => updateComponent(index, { radius: v })} onCommit={commitAdjustments} testId={'local-component-radius-' + index} />
                        </>
                      ) : (
                        <>
                          <ScrubSlider label={tz('Start X', '起点 X')} value={component.x0} range={[-0.2, 1.2]} snap={0.01} format={pct}
                            onChange={(v) => updateComponent(index, { x0: v })} onCommit={commitAdjustments} testId={'local-component-x0-' + index} />
                          <ScrubSlider label={tz('End X', '终点 X')} value={component.x1} range={[-0.2, 1.2]} snap={0.01} format={pct}
                            onChange={(v) => updateComponent(index, { x1: v })} onCommit={commitAdjustments} testId={'local-component-x1-' + index} />
                        </>
                      )}
                      <ScrubSlider label={tz('Feather', '羽化')} value={component.feather} range={[0, 1.5]} snap={0.05} format={pct}
                        onChange={(v) => updateComponent(index, { feather: v })} onCommit={commitAdjustments} testId={'local-component-feather-' + index} />
                    </div>
                  ))}
                </>
              )}
              {selected.kind === 'linear' && (
                <>
                  <ScrubSlider label={tz('Start X', '起点 X')} value={selected.x0} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ x0: v })} onCommit={commitAdjustments} testId="local-x0" />
                  <ScrubSlider label={tz('Start Y', '起点 Y')} value={selected.y0} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ y0: v })} onCommit={commitAdjustments} testId="local-y0" />
                  <ScrubSlider label={tz('End X', '终点 X')} value={selected.x1} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ x1: v })} onCommit={commitAdjustments} testId="local-x1" />
                  <ScrubSlider label={tz('End Y', '终点 Y')} value={selected.y1} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ y1: v })} onCommit={commitAdjustments} testId="local-y1" />
                </>
              )}
              {selected.kind === 'radial' && (
                <>
                  <ScrubSlider label={tz('Centre X', '中心 X')} value={selected.cx} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ cx: v })} onCommit={commitAdjustments} testId="local-cx" />
                  <ScrubSlider label={tz('Centre Y', '中心 Y')} value={selected.cy} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ cy: v })} onCommit={commitAdjustments} testId="local-cy" />
                  <ScrubSlider label={selected.radiusY === undefined ? tz('Radius', '半径') : tz('Horizontal radius', '横向半径')} value={selected.radius * 100} range={[2, 200]} snap={1} format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ radius: v / 100 })} onCommit={commitAdjustments} testId="local-radius" />
                  {selected.radiusY !== undefined && <ScrubSlider label={tz('Vertical radius', '纵向半径')} value={selected.radiusY * 100} range={[2, 200]} snap={1} format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ radiusY: v / 100 })} onCommit={commitAdjustments} testId="local-radius-y" />}
                  <ScrubSlider label={tz('Rotation', '旋转')} value={selected.angle ?? 0} range={[-180, 180]} zero={0} snap={1} format={(v) => `${Math.round(v)}°`} onChange={(v) => update({ angle: v })} onCommit={commitAdjustments} testId="local-angle" />
                </>
              )}
            </>
          )}
        </>
      )}
    </Section>
  );
}

function InstantCardSection() {
  const p = useSession((s) => s.sidecar.params);
  const gate = useSession((s) => s.gate);
  const noFilm = useSession((s) => s.sidecar.noFilm);
  const selection = useSession((s) => s.selection);
  const pair = useSession((s) => s.pair);
  const { cardVisible, development, gloss } = useFrameInstant();
  const setting = useSettings((s) => s.instantPaper);
  const frameBorder = useSession((s) => s.sidecar.border);
  const paper = frameBorder ?? setting;
  const paperStyles = usePaperStyles((s) => s.styles);
  const instant = instantFrameFamily(p.filmStock);
  const heldFrame = edgeEffective(p.filmEdge, gate);
  const cardHeldReason = noFilm
    ? tz('Film simulation is bypassed.', '当前不应用胶片模拟。')
    : heldFrame ? tz('Film Edge replaces the card.', '片边模式会替代相纸卡片。') : undefined;
  const captionHeldReason = !cardVisible
    ? tz('Turn the print card on first.', '请先打开相纸卡片。')
    : cardHeldReason;
  if (!instant || !selection || pair) return null;
  return (
    <Section id="instantCard" title={tz('Instant print', '拍立得相纸')}>
      <ToggleRow
        label={tz('Instant print card', '拍立得相纸卡片')}
        on={cardVisible}
        disabled={!!cardHeldReason}
        reason={cardHeldReason}
        onChange={(v) => setFrameInstant({ cardVisible: v }, selection)}
        testId="instant-card-toggle"
      />
      <InstantPrintFit compact />
      <InstantCaptionEditor compact disabled={!!captionHeldReason} reason={captionHeldReason} />
      <PillMenu
        label={tz('Paper border', '相纸边框')}
        value={paper}
        scrollable
        options={paperStyles.map((style) => ({
          value: style.id,
          label: tz(style.name.en, style.name.zh),
          group: tz(INSTANT_PAPER_GROUPS.find((g) => g.id === style.group)?.name.en ?? 'Classic',
            INSTANT_PAPER_GROUPS.find((g) => g.id === style.group)?.name.zh ?? '经典'),
        }))}
        onChange={setFrameBorder}
        testId="instant-paper"
        disabled={!!cardHeldReason}
        reason={cardHeldReason}
      />
      <ScrubSlider
        label={tz('Development', '显影')}
        value={Math.round(development * 100)}
        range={[0, 100]}
        zero={100}
        snap={1}
        format={(v) => `${Math.round(v)}%`}
        onChange={(v) => setFrameInstant({ development: v / 100 }, selection)}
        testId="instant-development"
      />
      <button
        className="btn"
        data-testid="instant-develop-again"
        onClick={() => {
          const settings = settingsStore.getState();
          settings.set('instantDevelopmentRun', settings.instantDevelopmentRun + 1);
        }}
      >
        {tz('Develop again', '重新显影')}
      </button>
      <ScrubSlider
        label={tz('Surface gloss', '表面光泽')}
        value={Math.round(gloss * 100)}
        range={[0, 100]}
        zero={35}
        snap={1}
        format={(v) => `${Math.round(v)}%`}
        onChange={(v) => setFrameInstant({ gloss: v / 100 }, selection)}
        testId="instant-gloss"
      />
    </Section>
  );
}
