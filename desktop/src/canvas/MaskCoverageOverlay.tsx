import { useEffect, useMemo, useRef, useState } from 'react';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { canvasGeometryFor, sourceGeometryFor } from '@shared/filmEdge';
import { legacyProcessVersions, renderProcessVersion } from '@shared/sidecar';
import type { SubjectOutcome } from '@shared/protocol';
import { SubjectNotice } from './SubjectNotice';
import { useI18n } from '../i18n';
import { hostPort, type MaskPreviewOptions } from '../ports/host';
import type { MaskLayer } from '../state/masks';
import { useSession } from '../state/session';

interface Props {
  session: string;
  /** A local grade or a print-side dodge/burn layer: coverage is shape-only. */
  layer: MaskLayer;
  frameWidth: number;
  frameHeight: number;
  left: number;
  top: number;
  width: number;
  height: number;
}

export function MaskCoverageOverlay({ session, layer, frameWidth, frameHeight, left, top, width, height }: Props) {
  const { t } = useI18n();
  const canvas = useRef<HTMLCanvasElement>(null);
  const mode = useSession((s) => s.maskOverlayMode);
  const params = useSession((s) => s.sidecar.params);
  const geometry = useSession((s) => s.sidecar.geometry);
  const gate = useSession((s) => s.gate);
  const noFilm = useSession((s) => !s.pair && s.gate.noFilm && s.sidecar.noFilm);
  const version = useSession((s) => renderProcessVersion(s.sidecar, s.hello?.process_versions ?? legacyProcessVersions));
  const modelKey = useSession((s) => layer.kind === 'subject'
    ? JSON.stringify([s.segmentationModelKey, s.hello?.ai_runtime?.ep_preference, s.hello?.ai_runtime?.device_id])
    : '');
  const detectingSubject = useSession((s) => layer.kind === 'subject' && s.subjectDetecting);
  const { kind, x0, y0, x1, y1, cx, cy, radius, radiusY, angle, feather, invert, strokes, enabled, components } = layer;
  const hidden = enabled === false;
  // Neither zoom/pan nor colour sliders change the saved mask coverage.
  const scale = 1024 / Math.max(1, frameWidth, frameHeight);
  const pixelWidth = Math.max(1, Math.round(frameWidth * scale));
  const pixelHeight = Math.max(1, Math.round(frameHeight * scale));
  const request = useMemo<MaskPreviewOptions>(() => ({
    width: pixelWidth, height: pixelHeight,
    // The host parses `mask_preview`'s layer as a local grade and reads shape and
    // `enabled` only (engine/host/local_adjust.cpp), so a dodge/burn layer needs
    // no grade fields — but `invert` must be a boolean, and its type is optional
    // on a print-side layer.
    layer: { kind, x0, y0, x1, y1, cx, cy, radius, radiusY, angle, feather, invert: invert === true, strokes, enabled, components },
    geometry: canvasGeometryFor(params, geometry, gate, noFilm),
    source_geometry: sourceGeometryFor(params, geometry, gate, noFilm) ?? GEOMETRY_DEFAULT,
    process_version: version,
    no_film: noFilm,
  }), [pixelWidth, pixelHeight, kind, x0, y0, x1, y1, cx, cy, radius, radiusY, angle, feather, invert, strokes, enabled, components, params, geometry, gate, noFilm, version]);
  const [result, setResult] = useState<{ session: string; request: MaskPreviewOptions; modelKey: string; pixels: Uint8Array | null; subjectOutcome?: SubjectOutcome }>();

  useEffect(() => {
    // A hidden layer draws nothing: skip the round trip entirely.
    if (detectingSubject || hidden) return;
    let cancelled = false;
    // Feather sliders can send many updates. Request coverage once motion pauses.
    const timer = window.setTimeout(() => {
      const port = hostPort();
      if (!port.maskPreview) return;
      void port.maskPreview(session, request).then(
        ({ pixels, subjectOutcome }) => { if (!cancelled) setResult({ session, request, modelKey, pixels, subjectOutcome }); },
        () => { if (!cancelled) setResult({ session, request, modelKey, pixels: null }); },
      );
    }, 100);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [session, request, modelKey, detectingSubject, hidden]);

  const current = result?.session === session && result.request === request && result.modelKey === modelKey ? result : undefined;
  const pixels = hidden ? undefined : current?.pixels;
  useEffect(() => {
    const context = canvas.current?.getContext('2d');
    if (!context || !pixels) return;
    const image = context.createImageData(pixelWidth, pixelHeight);
    for (let i = 0; i < pixels.length; ++i) {
      const weight = pixels[i]!;
      const offset = 4 * i;
      if (mode === 'red') {
        image.data[offset] = 255;
        image.data[offset + 3] = Math.round(weight * 0.55);
      } else {
        image.data[offset] = weight;
        image.data[offset + 1] = weight;
        image.data[offset + 2] = weight;
        image.data[offset + 3] = 255;
      }
    }
    context.putImageData(image, 0, 0);
  }, [pixels, mode, pixelWidth, pixelHeight]);

  return (
    <>
      <canvas ref={canvas} data-testid="mask-coverage" data-mode={mode} aria-hidden="true"
        width={pixelWidth} height={pixelHeight}
        style={{ position: 'absolute', left, top, width, height, pointerEvents: 'none', visibility: pixels ? 'visible' : 'hidden' }} />
      {pixels && !detectingSubject && <SubjectNotice outcome={current?.subjectOutcome} overlay />}
      {current && !pixels && !detectingSubject && !hidden && <div className="canvas-message" role="status">{t('maskCoverageOverlay.maskPreviewUnavailable')}</div>}
    </>
  );
}
