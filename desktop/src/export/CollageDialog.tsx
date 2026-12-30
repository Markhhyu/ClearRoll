// CollageDialog.tsx -- turn the picked frames into one instant-print poster.
//
// The host already knows how to render a finished proof of one frame (card,
// development, gloss and handwriting included). This dialog asks it for one
// proof per frame, lays the proofs out on a 2D poster, and lets the person
// drag and scale each print before saving it.

import { useEffect, useRef, useState } from 'react';
import { t } from '../i18n';
import { platform } from '../platform';
import type { ProofReply } from '../ports/exportHost';
import { sessionStore, useSession } from '../state/session';
import { settingsStore } from '../state/settings';
import { instantFrameFamily } from '@shared/instantFrame';
import { ScrubSlider } from '../controls/controls';
import { DEFAULT_RECIPES, type ExportRecipe } from './recipes';
import { projectSource, registerOutputs } from './projectExports';
import { captureExportFrames, renderProof } from './exporter';
import { instantCaptionSettings } from './captionSettings';
import {
  COLLAGE_HEIGHT, COLLAGE_STYLES, COLLAGE_WIDTH, collageHitTest, defaultTransforms, drawCollage,
  type CollageImage, type CollageStyle, type CollageTransform,
} from './collage';

const PREVIEW_WIDTH = 900;
const PREVIEW_HEIGHT = 1125;

function proofCanvas(image: ProofReply): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  canvas.width = image.width;
  canvas.height = image.height;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('2D canvas is unavailable');
  if (image.format === 'rgba16') {
    const out = new Uint8ClampedArray(image.width * image.height * 4);
    for (let i = 0, j = 0; i < out.length; i += 4, j += 8) {
      // Little-endian UNORM16; the high byte is the 8-bit value.
      out[i] = image.data[j + 1]!;
      out[i + 1] = image.data[j + 3]!;
      out[i + 2] = image.data[j + 5]!;
      out[i + 3] = 255;
    }
    ctx.putImageData(new ImageData(out, image.width, image.height), 0, 0);
  } else {
    ctx.putImageData(new ImageData(new Uint8ClampedArray(image.data), image.width, image.height), 0, 0);
  }
  return canvas;
}

const title = () => t('collageDialog.spektraInstant');

export function CollageDialog({ frames, onClose }: { frames: readonly string[]; onClose: () => void }) {
  const catalog = useSession((s) => s.catalog);
  const gate = useSession((s) => s.gate);
  const hello = useSession((s) => s.hello);
  const [style, setStyle] = useState<CollageStyle>('grid');
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [status, setStatus] = useState('');
  const [transforms, setTransforms] = useState<CollageTransform[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const sources = useRef<ReturnType<typeof projectSource>[]>([]);
  const proofs = useRef<CollageImage[] | null>(null);
  const drag = useRef<{ id: number; index: number; startX: number; startY: number; originX: number; originY: number } | null>(null);
  const cancelled = useRef(false);
  const generation = useRef(0);

  const applyDefault = (nextStyle: CollageStyle, count: number) => {
    setTransforms(defaultTransforms(count, nextStyle));
    setSelected(null);
    setReady(true);
  };

  const compose = (nextStyle: CollageStyle) => {
    const images = proofs.current;
    if (!images?.length) return;
    setStyle(nextStyle);
    applyDefault(nextStyle, images.length);
  };

  const generate = async (nextStyle: CollageStyle, force = false) => {
    // Switching between Grid / Strip / Scrapbook reuses the rendered proofs;
    // only "Rebuild" (or the first open) pays for another round of renders.
    if (!force && proofs.current) { compose(nextStyle); return; }
    if (busy) return;
    cancelled.current = false;
    proofs.current = null;
    setBusy(true);
    setReady(false);
    setStatus(t('collageDialog.renderingTheProofs'));
    const gen = ++generation.current;
    try {
      const paths = frames.slice(0, 9);
      const state = sessionStore.getState();
      const selectedFrame = state.selection && paths.includes(state.selection) ? {
        path: state.selection,
        nativeSizePending: state.nativeSizePending,
        session: !state.developing && !state.redecoding ? state.engineSession ?? undefined : undefined,
        sidecar: structuredClone(state.sidecar),
        native: state.nativeSize ?? undefined, metadata: state.metadata, pair: state.pair, pairInfo: state.pairInfo,
      } : null;
      const caption = instantCaptionSettings();
      const settings = settingsStore.getState();
      const frameOptions = hello?.frame_options;
      const finish = { development: settings.instantDevelopment, gloss: settings.instantGloss, paper: settings.instantPaper };
      // The shared snapshot takes the saved border and exact pack pin from
      // each frame separately (including the editor's unsaved selection).
      const prepared = await captureExportFrames(paths, selectedFrame, catalog, gate,
        settings.recalculateEffectsAfterCrop, () => cancelled.current || gen !== generation.current, settings, caption, finish);
      if (cancelled.current || gen !== generation.current) return;
      const recipe: ExportRecipe = { ...DEFAULT_RECIPES[0]!, format: 'jpeg', longEdge: 1600, instantFrame: true };
      const rendered: typeof sources.current = [];
      const images: CollageImage[] = [];
      let skipped = 0;
      for (const [index, item] of prepared.entries()) {
        if (cancelled.current || gen !== generation.current) return;
        if ('error' in item) { skipped += 1; continue; }
        setStatus(t('collageDialog.renderingOf', { value: index + 1, valueNext: prepared.length }));
        const proof = await renderProof(recipe, item.frame, catalog, hello?.methods, 'srgb', 1600, gen,
          { frameOptions, processVersions: hello?.process_versions, cancelled: () => cancelled.current || gen !== generation.current });
        if (!proof) continue;
        rendered.push(projectSource(item.frame));
        images.push({
          width: proof.width, height: proof.height, source: proofCanvas(proof),
          instant: !item.frame.noFilm && !!instantFrameFamily(item.frame.params.filmStock),
        });
      }
      if (cancelled.current || gen !== generation.current) return;
      if (!images.length) throw new Error(t('collageDialog.noFrameCouldBeRenderedForThe'));
      sources.current = rendered;
      proofs.current = images;
      compose(nextStyle);
      setStatus(skipped
        ? t('collageDialog.printsSkipped', { value: images.length, skipped })
        : t('collageDialog.prints', { value: images.length }));
    } catch (error) {
      if (gen === generation.current) {
        setReady(false);
        setStatus(error instanceof Error ? error.message : String(error));
      }
    } finally {
      if (gen === generation.current) setBusy(false);
    }
  };

  useEffect(() => {
    void generate(style);
    return () => { cancelled.current = true; };
    // The dialog opens once; changing the style calls generate explicitly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const c = canvas.current;
    if (!c || !ready || !proofs.current) return;
    drawCollage(c, proofs.current, style, transforms, selected ?? -1, title());
  }, [ready, style, transforms, selected]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const onWheel = (event: WheelEvent) => {
      if (selected === null) return;
      event.preventDefault();
      const factor = Math.exp(-event.deltaY * 0.0015);
      setTransforms((current) => current.map((transform, i) => i === selected
        ? { ...transform, scale: Math.max(0.25, Math.min(4, transform.scale * factor)) }
        : transform));
    };
    c.addEventListener('wheel', onWheel, { passive: false });
    return () => c.removeEventListener('wheel', onWheel);
  }, [selected]);

  const point = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return {
      x: ((event.clientX - rect.left) / rect.width) * PREVIEW_WIDTH,
      y: ((event.clientY - rect.top) / rect.height) * PREVIEW_HEIGHT,
    };
  };

  const onPointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (!ready || busy || !proofs.current) return;
    const p = point(event);
    const hit = collageHitTest(p.x, p.y, proofs.current, style, transforms, PREVIEW_WIDTH, PREVIEW_HEIGHT);
    setSelected(hit);
    if (hit === null) return;
    const transform = transforms[hit]!;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = {
      id: event.pointerId, index: hit, startX: p.x, startY: p.y, originX: transform.x, originY: transform.y,
    };
  };

  const onPointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const gesture = drag.current;
    if (!gesture || gesture.id !== event.pointerId) return;
    const p = point(event);
    const dx = (p.x - gesture.startX) / PREVIEW_WIDTH;
    const dy = (p.y - gesture.startY) / PREVIEW_HEIGHT;
    setTransforms((current) => current.map((transform, i) => i === gesture.index ? {
      ...transform,
      x: Math.max(-0.15, Math.min(1.15, gesture.originX + dx)),
      y: Math.max(-0.15, Math.min(1.15, gesture.originY + dy)),
    } : transform));
  };

  const onPointerUp = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (drag.current?.id === event.pointerId) drag.current = null;
  };

  const updateSelected = (patch: Partial<CollageTransform>) => {
    if (selected === null) return;
    setTransforms((current) => current.map((transform, i) => i === selected ? { ...transform, ...patch } : transform));
  };

  const resetSelected = () => {
    if (selected === null || !proofs.current) return;
    const fresh = defaultTransforms(proofs.current.length, style)[selected];
    if (fresh) setTransforms((current) => current.map((transform, i) => i === selected ? fresh : transform));
  };

  const save = async () => {
    if (!proofs.current || !ready) return;
    const rendered = sources.current;
    const out = document.createElement('canvas');
    out.width = COLLAGE_WIDTH;
    out.height = COLLAGE_HEIGHT;
    drawCollage(out, proofs.current, style, transforms, -1, title());
    const path = await platform().pickSave(t('collageDialog.saveTheCollage'), 'instant-collage.jpg', 'jpg');
    if (!path) return;
    const blob = await new Promise<Blob | null>((resolve) => out.toBlob(resolve, 'image/jpeg', 0.92));
    if (!blob) { setStatus(t('collageDialog.theJpegCouldNotBeEncoded')); return; }
    try {
      const bytes = new Uint8Array(await blob.arrayBuffer());
      // Hash the encoded JPEG, before the destination can be replaced.
      const digest = await crypto.subtle?.digest('SHA-256', bytes).catch(() => undefined);
      const contentSha256 = digest && Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
      await platform().saveImage(path, bytes);
      const exportedAt = Date.now();
      const registration = await registerOutputs(rendered.map((source) => ({
        ...source, path, exportedAt, ...(contentSha256 && { contentSha256 }), width: out.width, height: out.height,
      })));
      const saved = t('collageDialog.saved', { path });
      setStatus(registration === 'unconfirmed' ? saved + ' ' + t('exportPage.projectUnconfirmed') : saved);
    } catch (error) {
      setStatus(error instanceof Error ? error.message : String(error));
    }
  };

  const choose = (next: CollageStyle) => {
    if (next === style || busy) return;
    compose(next);
  };

  const current = selected !== null ? transforms[selected] : undefined;
  return (
    <div className="collage-backdrop" onPointerDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="collage-dialog" role="dialog" aria-modal="true" aria-label={t('collageDialog.instantCollage')}>
        <div className="collage-head">
          <strong>{t('collageDialog.instantCollage')}</strong>
          <span className="caption">{t('collageDialog.picked', { value: frames.length })}</span>
          <button className="icon-btn" aria-label={t('collageDialog.close')} onClick={onClose}>×</button>
        </div>
        <div className="collage-tools">
          {COLLAGE_STYLES.map((choice) => (
            <button key={choice.id} data-testid={`collage-${choice.id}`}
              className={'chip' + (choice.id === style ? ' on' : '')} onClick={() => choose(choice.id)}>
              {choice.label()}
            </button>
          ))}
          <span className="caption" style={{ marginLeft: 'auto' }}>{status}</span>
        </div>
        <div className="collage-stage">
          <canvas
            ref={canvas}
            data-testid="collage-canvas"
            data-poster={`${COLLAGE_WIDTH}x${COLLAGE_HEIGHT}`}
            data-selected={selected ?? ''}
            data-transform={current ? JSON.stringify(current) : ''}
            width={PREVIEW_WIDTH}
            height={PREVIEW_HEIGHT}
            style={{ display: ready ? 'block' : 'none' }}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={() => { drag.current = null; }}
          />
          {!ready && <div className="collage-placeholder">{busy ? t('collageDialog.buildingTheCollage') : status}</div>}
        </div>
        {current && selected !== null && (
          <div className="collage-selection" data-testid="collage-selection">
            <span className="caption">{t('collageDialog.print', { value: selected + 1 })}</span>
            <ScrubSlider
              label={t('dateSize')}
              value={Math.round(current.scale * 100)}
              range={[25, 400]}
              zero={100}
              snap={1}
              format={(v) => `${Math.round(v)}%`}
              onChange={(v) => updateSelected({ scale: v / 100 })}
              testId="collage-scale"
            />
            <ScrubSlider
              label={t('cropRotate')}
              value={Math.round(current.rotation)}
              range={[-180, 180]}
              zero={0}
              snap={1}
              format={(v) => `${Math.round(v)}°`}
              onChange={(v) => updateSelected({ rotation: v })}
              testId="collage-rotate"
            />
            <button className="btn" onClick={resetSelected}>{t('collageDialog.resetPrint')}</button>
          </div>
        )}
        <div className="collage-actions">
          <span className="caption">{t('collageDialog.dragToMoveSelectOneThenWheel')}</span>
          <button className="btn" disabled={busy} onClick={() => void generate(style, true)}>{t('collageDialog.rebuild')}</button>
          <button className="btn primary" data-testid="collage-save" disabled={busy || !ready} onClick={() => void save()}>
            {t('collageDialog.saveJpeg')}
          </button>
        </div>
      </div>
    </div>
  );
}
