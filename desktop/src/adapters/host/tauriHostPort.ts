// tauriHostPort.ts - the HostPort adapter over the existing host client.
//
// This is the composition root's choice, not the state layer's: `host()`
// already picks the Tauri transport or the browser shim, and the adapter only
// narrows it to the port the application sees.

import { invoke } from '@tauri-apps/api/core';
import { host } from '../../host/client';
import { inTauri } from '../../host/transport';
import type { DisplayImage } from '@shared/displayImage';
import type { HostImage, HostPort, RenderOptions, RenderViewOptions } from '../../ports/host';

function image(pixels: DisplayImage): HostImage {
  return { ...pixels, format: pixels.format ?? 'rgba8' };
}

export function createTauriHostPort(): HostPort {
  return {
    state: () => host().state(),
    hello: () => host().hello(),
    restart: () => host().restart(),
    diagnostics: () => host().diagnostics(),
    memoryReport: (timeoutMs) => host().memoryReport(timeoutMs),
    onState: (cb) => host().onState(cb),
    onEvent: (cb) => host().onEvent(cb),
    configureAiRuntime: (patch) => host().configureAiRuntime(patch),
    aiRuntimeStatus: () => host().aiRuntimeStatus(),
    aiUnload: (task) => host().aiUnload(task),
    async setProfileRoots(roots) { if (inTauri()) await invoke('host_set_profile_roots', { roots }); },
    open: (path, params, decode, processVersion) => host().open(path, params, decode, processVersion),
    openPair: (path, params, pair, processVersion) => host().openPair(path, params, pair, processVersion),
    close: (session) => host().close(session),
    async render(session, tier, opts: RenderOptions = {}) {
      const reply = await host().render(session, tier, opts);
      return { ...reply, format: reply.format ?? 'rgba8' };
    },
    async renderView(session, tier, opts: RenderViewOptions) {
      const reply = await host().renderView(session, tier, opts);
      return { ...reply, format: reply.format ?? 'rgba8' };
    },
    prepareLinearPreview: (session, opts, isCurrent) => host().prepareLinearPreview(session, opts, isCurrent),
    maskPreview: (session, opts) => host().maskPreview(session, opts),
    async renderSource(session, opts) {
      return image(await host().renderSource(session, opts));
    },
    updatePair: (session, pair, params, processVersion) => host().updatePair(session, pair, params, processVersion),
    setParams: (session, delta) => host().setParams(session, delta),
    redecode: (session, decode, processVersion) => host().redecode(session, decode, processVersion),
    sceneLatitude: (session, request, snapshot) => host().sceneLatitude(session, request, snapshot),
    solve: (session, target) => host().solve(session, target),
    pickNeutral: (session, x, y, processVersion, side) => host().pickNeutral(session, x, y, processVersion, side),
    sampleLinearPrint: (session, x, y, processVersion, radius) => host().sampleLinearPrint(session, x, y, processVersion, radius),
    async thumbnail(path, longEdge, embeddedOnly) {
      return image(await host().thumbnail(path, longEdge, embeddedOnly));
    },
    probe: (path) => host().probe(path),
    prefetch: (items) => host().prefetch(items),
    retouchApply: (session, op, ops, progressId) => host().retouchApply(session, op, ops, progressId),
    retouchSync: (session, ops, progressId) => host().retouchSync(session, ops, progressId),
    cancel: (session, progressId) => host().cancel(session, progressId),
  };
}
