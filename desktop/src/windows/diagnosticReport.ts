// Sharing diagnostics is explicit. The default bundle has no paths, filenames,
// command arguments, stderr or recipe metadata; the in-app view can show them.

import type { TelemetrySnapshot } from '../state/telemetry';

export interface DiagnosticReportExtras {
  pool?: unknown;
  packs?: unknown;
  telemetry?: TelemetrySnapshot | null;
}

function summarizePool(pool: unknown, includePaths: boolean) {
  if (!pool || typeof pool !== 'object') return undefined;
  const p = pool as { workers?: number; max?: number; processes?: number; states?: Array<{ index?: number; busy?: boolean; state?: { phase?: string }; diagnostics?: unknown }> };
  if (includePaths) return pool;
  return {
    workers: p.workers,
    max: p.max,
    processes: p.processes,
    states: Array.isArray(p.states)
      ? p.states.map((w) => ({ index: w.index, busy: w.busy, phase: w.state?.phase }))
      : [],
  };
}

function summarizePacks(packs: unknown, includePaths: boolean) {
  if (!packs || typeof packs !== 'object') return undefined;
  const list = packs as { root?: string; packs?: Array<{ id?: string; version?: string; kind?: string | null; active?: string | null; disabled?: boolean; blocked?: boolean; outOfRange?: boolean; modelTask?: string | null; modelBackend?: string | null; activationError?: string | null }> };
  if (!Array.isArray(list.packs)) return undefined;
  return {
    ...(includePaths && list.root ? { root: list.root } : {}),
    count: list.packs.length,
    items: list.packs.map((pack) => ({
      id: pack.id,
      version: pack.version,
      kind: pack.kind ?? undefined,
      active: pack.active ?? undefined,
      disabled: pack.disabled || undefined,
      blocked: pack.blocked || undefined,
      outOfRange: pack.outOfRange || undefined,
      modelTask: pack.modelTask ?? undefined,
      modelBackend: pack.modelBackend ?? undefined,
      activationError: includePaths ? pack.activationError ?? undefined : undefined,
    })),
  };
}

function summarizeTelemetry(telemetry: TelemetrySnapshot | null | undefined, includePaths: boolean) {
  if (!telemetry) return undefined;
  return {
    renderer: telemetry.renderer,
    lastHistogramGpuAccelerated: telemetry.lastHistogramGpuAccelerated,
    gpuHistogramCount: telemetry.gpuHistogramCount,
    cpuHistogramCount: telemetry.cpuHistogramCount,
    canvasDrawCount: telemetry.canvasDrawCount,
    renderCount: telemetry.renderCount,
    recentRenders: telemetry.recentRenders,
    errorCount: telemetry.errorCount,
    recentErrors: includePaths
      ? telemetry.recentErrors
      : telemetry.recentErrors.map((e) => ({ kind: e.kind, at: e.at })),
  };
}

export function diagnosticReport(
  app: { version?: string; os?: string } | null,
  hello: unknown,
  diagnostics: unknown,
  includePaths: boolean,
  memory?: unknown,
  extras?: DiagnosticReportExtras,
) {
  const h = hello as { host_version?: string; build_info?: string; backend?: { api?: string; device_name?: string }; methods?: string[]; view_formats?: string[] } | null;
  const d = diagnostics as { state?: { phase?: string }; launch?: { origin?: string; mock?: boolean } } | null;
  const renderPool = summarizePool(extras?.pool, includePaths);
  const installedPacks = summarizePacks(extras?.packs, includePaths);
  const frontendTelemetry = summarizeTelemetry(extras?.telemetry, includePaths);
  return {
    generated_at: new Date().toISOString(),
    app: { version: app?.version, os: app?.os },
    engine: {
      host_version: h?.host_version,
      build_info: h?.build_info,
      backend: { api: h?.backend?.api, device_name: h?.backend?.device_name },
      view_formats: h?.view_formats,
      methods: h?.methods,
    },
    engine_memory_ledger: memory,
    host: includePaths ? diagnostics : { phase: d?.state?.phase, launch_origin: d?.launch?.origin, mock: d?.launch?.mock },
    ...(renderPool !== undefined ? { render_pool: renderPool } : {}),
    ...(installedPacks !== undefined ? { packs: installedPacks } : {}),
    ...(frontendTelemetry !== undefined ? { frontend_telemetry: frontendTelemetry } : {}),
    includes_paths_and_logs: includePaths,
  };
}
