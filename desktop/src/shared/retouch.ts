// retouch.ts — pure non-destructive pre-film object removal model, validation,
// wire serialization, and canvas<->source coordinate helpers.
//
// Strokes are stored in normalised source coordinates [0, 1] (before crop and
// rotation) so crops, straightening, film stock changes and exports stay locked
// to the underlying scene features.

import { outputPoint, sourcePoint, type Geometry, type Point, type Size } from './geometry.ts';
import { clamp } from './params.ts';

export type RetouchMode = 'fast' | 'smart' | 'clone' | 'heal';

function retouchMode(raw: unknown): RetouchMode {
  return raw === 'smart' || raw === 'clone' || raw === 'heal' ? raw : 'fast';
}

export function isSampledRetouch(mode: RetouchMode): boolean {
  return mode === 'clone' || mode === 'heal';
}

function sourcePointTuple(raw: unknown): [number, number] | undefined {
  if (!Array.isArray(raw) || raw.length !== 2) return undefined;
  const [x, y] = raw;
  if (typeof x !== 'number' || typeof y !== 'number' || !(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return undefined;
  return [x, y];
}

export interface RetouchStroke {
  /** Normalised source-image coordinates in stroke order ([0, 1]). */
  points: [number, number][];
  /** Brush radius as a fraction of the source image's short side. */
  radius: number;
  /** An erase stroke subtracts from the positive strokes inside this op. */
  erase?: boolean;
}

export interface RetouchModelRef {
  /** Model pack id or local model identifier. */
  id: string;
  /** Optional semantic version of the installed model pack. */
  version?: string;
  /** Optional lowercase SHA-256 hex digest of the weights file for exact reproducibility. */
  sha256?: string;
}

export interface RetouchOp {
  id: string;
  enabled: boolean;
  mode: RetouchMode;
  /** Donor point in source coordinates, aligned with the first positive stroke point. */
  source?: [number, number];
  seed: number;
  /** 0..1 feather softness as a fraction of the brush radius. */
  feather: number;
  /** Optional subject-edge protection using active subject segmentation. */
  protectSubject?: boolean;
  /** Optional AI model provenance recorded when the patch was produced. */
  model?: RetouchModelRef;
  strokes: RetouchStroke[];
}

function num(v: unknown, fallback: number): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : fallback;
}

function obj(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

function sanitizeModelRef(raw: unknown): RetouchModelRef | undefined {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return undefined;
  const o = raw as Record<string, unknown>;
  const id = typeof o.id === 'string' ? o.id.trim() : '';
  if (!id) return undefined;
  const version = typeof o.version === 'string' && o.version.trim() ? o.version.trim() : undefined;
  const rawSha = typeof o.sha256 === 'string' ? o.sha256.trim().toLowerCase() : '';
  const sha256 = /^[0-9a-f]{16,128}$/.test(rawSha) ? rawSha : undefined;
  return {
    id,
    ...(version ? { version } : {}),
    ...(sha256 ? { sha256 } : {}),
  };
}

export function createRetouchOp(input: {
  id?: string;
  mode?: RetouchMode;
  source?: [number, number];
  feather?: number;
  seed?: number;
  protectSubject?: boolean;
  model?: RetouchModelRef;
  strokes: RetouchStroke[];
}): RetouchOp {
  const id = input.id?.trim() || `retouch-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
  const model = sanitizeModelRef(input.model);
  return clampRetouchOp({
    id,
    enabled: true,
    mode: input.mode ?? 'fast',
    ...(input.source ? { source: input.source } : {}),
    seed: input.seed ?? Math.floor(Math.random() * 0x7fffffff),
    feather: input.feather ?? 0.25,
    ...(input.protectSubject ? { protectSubject: true } : {}),
    ...(model ? { model } : {}),
    strokes: input.strokes,
  });
}

function clampStrokes(raw: unknown): RetouchStroke[] {
  if (!Array.isArray(raw)) return [];
  const out: RetouchStroke[] = [];
  for (const entry of raw.slice(0, 128)) {
    const o = obj(entry);
    const points: [number, number][] = [];
    if (Array.isArray(o.points)) {
      for (const pt of o.points.slice(0, 4096)) {
        if (!Array.isArray(pt) || pt.length < 2) continue;
        const x = Number(pt[0]);
        const y = Number(pt[1]);
        if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
        points.push([clamp(x, 0, 1), clamp(y, 0, 1)]);
      }
    }
    if (!points.length) continue;
    out.push({
      points,
      radius: clamp(num(o.radius, 0.03), 0.002, 0.35),
      ...(o.erase === true ? { erase: true } : {}),
    });
  }
  return out;
}

export function clampRetouchOp(op: RetouchOp): RetouchOp {
  const mode = retouchMode(op.mode);
  const source = isSampledRetouch(mode) ? sourcePointTuple(op.source) : undefined;
  const seed = Number.isFinite(op.seed) ? Math.max(0, Math.round(op.seed)) : 0;
  const model = sanitizeModelRef(op.model);
  return {
    id: op.id.trim() || 'retouch-1',
    enabled: op.enabled !== false,
    mode,
    ...(source ? { source } : {}),
    seed,
    feather: clamp(num(op.feather, 0.25), 0, 1),
    ...(op.protectSubject ? { protectSubject: true } : {}),
    ...(model ? { model } : {}),
    strokes: clampStrokes(op.strokes),
  };
}

export function decodeRetouchOps(raw: unknown): RetouchOp[] | undefined {
  if (!Array.isArray(raw) || raw.length === 0) return undefined;
  const out: RetouchOp[] = [];
  for (const entry of raw.slice(0, 64)) {
    const o = obj(entry);
    const id = typeof o.id === 'string' && o.id.trim() ? o.id.trim() : `retouch-${out.length + 1}`;
    const strokes = clampStrokes(o.strokes);
    if (!strokes.some((s) => !s.erase)) continue;
    const mode = retouchMode(o.mode);
    const source = sourcePointTuple(o.source);
    if (isSampledRetouch(mode) && !source) continue;
    const model = sanitizeModelRef(o.model);
    out.push(clampRetouchOp({
      id,
      enabled: o.enabled !== false,
      mode,
      ...(source ? { source } : {}),
      seed: num(o.seed, 0),
      feather: num(o.feather, 0.25),
      protectSubject: o.protectSubject === true,
      ...(model ? { model } : {}),
      strokes,
    }));
  }
  return out.length ? out : undefined;
}

export function encodeRetouchOps(ops: readonly RetouchOp[] | undefined): RetouchOp[] | undefined {
  if (!ops?.length) return undefined;
  const cleaned = ops.map(clampRetouchOp).filter((op) =>
    (!isSampledRetouch(op.mode) || op.source) && op.strokes.some((s) => !s.erase));
  return cleaned.length ? cleaned : undefined;
}

export function wireRetouchOps(ops: readonly RetouchOp[] | undefined): Record<string, unknown>[] {
  return (encodeRetouchOps(ops) ?? []).map((op) => ({
    id: op.id,
    enabled: op.enabled,
    mode: op.mode,
    ...(op.source ? { source: op.source } : {}),
    seed: op.seed,
    feather: op.feather,
    ...(op.protectSubject ? { protectSubject: true } : {}),
    strokes: op.strokes.map((s) => ({
      points: s.points,
      radius: s.radius,
      ...(s.erase ? { erase: true } : {}),
    })),
  }));
}

export function canvasNormToSourceNorm(pt: Point, geometry: Geometry, sourceSize: Size): Point {
  const mapped = sourcePoint(geometry, pt, sourceSize);
  return { x: clamp(mapped.x, 0, 1), y: clamp(mapped.y, 0, 1) };
}

export function sourceNormToCanvasNorm(pt: Point, geometry: Geometry, sourceSize: Size): Point {
  return outputPoint(geometry, pt, sourceSize);
}
