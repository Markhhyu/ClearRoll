// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { ALL_FEATURES } from '@shared/params';
import { createRetouchOp } from '@shared/retouch';

const retouchApplyMock = vi.fn(async () => ({
  op_id: 'retouch-test-1',
  bbox: { x: 0, y: 0, w: 512, h: 512 },
  backend_used: 'onnx:DirectML',
  elapsed_ms: 42,
  cache_hit: false,
  applied_count: 1,
}));
const retouchSyncMock = vi.fn(async () => ({
  applied_count: 0,
  cache_hits: 0,
  elapsed_ms: 1,
}));
const cancelMock = vi.fn(async () => true);
let eventListener: ((ev: Record<string, unknown>) => void) | null = null;

vi.mock('../host/client', () => ({
  HostCallError: class extends Error {},
  host: () => ({}),
}));
vi.mock('../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p,
  dirName: (p: string) => p,
}));

import { installHostPort } from '../ports/host';
import { sessionStore, setRetouchActive, startRetouchDraftStroke, updateRetouchDraft } from '../state/session';
import { settingsStore } from '../state/settings';
import { RETOUCH_DRAFT_DEFAULT } from '../state/retouch';
import { setLanguage } from '../i18n';
import { RetouchOverlay } from '../canvas/RetouchOverlay';
import { RetouchSection } from './RetouchSection';

let root: Root;
let div: HTMLDivElement;

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  retouchApplyMock.mockClear();
  retouchSyncMock.mockClear();
  cancelMock.mockClear();
  eventListener = null;
  installHostPort({
    retouchApply: retouchApplyMock,
    retouchSync: retouchSyncMock,
    cancel: cancelMock,
    onEvent: (cb: (ev: Record<string, unknown>) => void) => {
      eventListener = cb;
      return () => { if (eventListener === cb) eventListener = null; };
    },
  } as never);
  setLanguage('english');
  settingsStore.setState({ collapsedSections: {}, settingsPage: 'general', aiSmartModelPath: '', aiSmartCliPath: '' });
  sessionStore.setState({
    sidecar: structuredClone(newSidecar()),
    selection: 'D:/photos/test.dng',
    engineSession: 's1',
    hello: null,
    settingsOpen: false,
    inpaintFastModelInstalled: true,
    inpaintSmartModelInstalled: false,
    segmentationModelInstalled: true,
    retouchActive: false,
    retouchDraft: { ...RETOUCH_DRAFT_DEFAULT, strokes: [] },
    retouchBusy: false,
    retouchProgress: null,
    retouchActiveProgressId: null,
    retouchError: null,
    retouchHighlightId: null,
    gate: ALL_FEATURES,
    nativeSize: { width: 1200, height: 800 },
    batchExporting: false,
    pair: null,
    pairInfo: null,
    undo: [],
    redo: [],
  });
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await act(async () => root.render(<RetouchSection />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('RetouchSection', () => {
  it('requires a donor and sends a clone without an AI model', async () => {
    const clone = div.querySelector('[data-testid=retouch-mode-clone]') as HTMLButtonElement;
    const apply = div.querySelector('[data-testid=retouch-apply]') as HTMLButtonElement;
    await act(async () => {
      sessionStore.setState({ inpaintFastModelInstalled: false, inpaintSmartModelInstalled: false });
      clone.click();
    });
    expect(div.querySelector('[data-testid=retouch-install-fast-pack]')).toBeNull();
    const pick = div.querySelector('[data-testid=retouch-pick-source]') as HTMLButtonElement;
    await act(async () => {
      pick.click();
      startRetouchDraftStroke([0.5, 0.5]);
    });
    expect(sessionStore.getState().retouchDraft.pickSource).toBe(true);
    expect(apply.disabled).toBe(true);
    await act(async () => {
      updateRetouchDraft({ source: [0.25, 0.35], pickSource: false });
      startRetouchDraftStroke([0.5, 0.5]);
    });
    expect(apply.disabled).toBe(false);
    await act(async () => { apply.click(); });
    expect(sessionStore.getState().sidecar.retouch?.[0]).toMatchObject({
      mode: 'clone', source: [0.25, 0.35],
      strokes: [{ points: [[0.5, 0.5]] }],
    });
  });

  it('supports painting multiple strokes and clicking Apply removal', async () => {
    const fastTab = div.querySelector('[data-testid=retouch-mode-fast]') as HTMLButtonElement;
    const smartTab = div.querySelector('[data-testid=retouch-mode-smart]') as HTMLButtonElement;
    const paintBtn = div.querySelector('[data-testid=retouch-paint-toggle]') as HTMLButtonElement;
    const applyBtn = div.querySelector('[data-testid=retouch-apply]') as HTMLButtonElement;
    expect(fastTab.getAttribute('aria-selected')).toBe('true');
    expect(fastTab.className).toContain('on');
    expect(smartTab.getAttribute('aria-selected')).toBe('false');
    expect(applyBtn.className).toContain('primary');
    expect(applyBtn.textContent).toContain('Apply Fast');
    expect(applyBtn.disabled).toBe(true);
    expect(div.querySelector('[data-testid=retouch-nofilm-hint]')).toBeNull();

    await act(async () => {
      paintBtn.click();
    });
    expect(sessionStore.getState().retouchActive).toBe(true);
    expect(div.querySelector('[data-testid=retouch-nofilm-hint]')?.textContent).toContain('temporarily bypassed');

    await act(async () => {
      startRetouchDraftStroke([0.25, 0.25]);
      startRetouchDraftStroke([0.65, 0.45]);
    });

    expect(applyBtn.disabled).toBe(false);
    expect(applyBtn.textContent).toContain('(2)');

    await act(async () => {
      applyBtn.click();
    });

    expect(retouchApplyMock).toHaveBeenCalledTimes(1);
    expect(sessionStore.getState().sidecar.retouch).toHaveLength(1);
    expect(sessionStore.getState().retouchDraft.strokes).toHaveLength(0);
    expect(sessionStore.getState().undo).toHaveLength(1);

    await act(async () => {
      paintBtn.click();
    });
    expect(sessionStore.getState().retouchActive).toBe(false);
    expect(div.querySelector('[data-testid=retouch-nofilm-hint]')).toBeNull();
  });

  it('shows single-photo notice in half-frame Pair mode', async () => {
    await act(async () => {
      setRetouchActive(false);
      sessionStore.setState({ pair: { left: { path: 'a.jpg', decode: newSidecar().decode }, right: null } as never });
    });
    expect(div.querySelector('[data-testid=retouch-pair-hint]')?.textContent).toContain('single photos');
    expect(div.querySelector('[data-testid=retouch-paint-toggle]')).toBeNull();
  });

  it('prompts to install removal model pack when absent and allows op toggle/delete', async () => {
    const op = createRetouchOp({ id: 'r-saved', strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }] });
    await act(async () => {
      sessionStore.setState({
        inpaintFastModelInstalled: false,
        sidecar: { ...structuredClone(newSidecar()), retouch: [op] },
      });
    });

    const installBtn = div.querySelector('[data-testid=retouch-install-fast-pack]') as HTMLButtonElement;
    expect(installBtn).not.toBeNull();
    await act(async () => installBtn.click());
    expect(settingsStore.getState().settingsPage).toBe('packs');
    expect(sessionStore.getState().settingsOpen).toBe(true);
    expect(sessionStore.getState().packsAutoCheck).toBe(true);

    const toggleBtn = div.querySelector('[data-testid=retouch-op-toggle-r-saved]') as HTMLButtonElement;
    await act(async () => toggleBtn.click());
    expect(retouchSyncMock).toHaveBeenCalled();
    expect(sessionStore.getState().sidecar.retouch?.[0]?.enabled).toBe(false);

    const delBtn = div.querySelector('[data-testid=retouch-op-delete-r-saved]') as HTMLElement;
    await act(async () => delBtn.click());
    expect(sessionStore.getState().sidecar.retouch).toBeUndefined();
  });

  it('allows selecting Smart mode when unconfigured, streams progress with Cancel, and regenerates smart ops', async () => {
    const smartModeBtn = div.querySelector('[data-testid=retouch-mode-smart]') as HTMLButtonElement;
    const applyBtnBefore = div.querySelector('[data-testid=retouch-apply]') as HTMLButtonElement;
    expect(smartModeBtn.disabled).toBe(false);
    await act(async () => smartModeBtn.click());
    expect(smartModeBtn.getAttribute('aria-selected')).toBe('true');
    expect(smartModeBtn.className).toContain('on');
    expect(applyBtnBefore.textContent).toContain('Apply Smart');
    expect(div.querySelector('[data-testid=retouch-smart-setup-tip]')).not.toBeNull();
    expect(div.querySelector('[data-testid=retouch-configure-smart]')).not.toBeNull();

    let resolveApply!: (value: { op_id: string; bbox: { x: number; y: number; w: number; h: number }; backend_used: string; elapsed_ms: number; cache_hit: boolean; applied_count: number }) => void;
    retouchApplyMock.mockImplementationOnce(() => new Promise((resolve) => { resolveApply = resolve; }));

    await act(async () => {
      setRetouchActive(true);
      startRetouchDraftStroke([0.4, 0.4]);
    });
    const applyBtn = div.querySelector('[data-testid=retouch-apply]') as HTMLButtonElement;
    await act(async () => applyBtn.click());

    const progressId = sessionStore.getState().retouchActiveProgressId;
    expect(progressId).toBeTruthy();
    await act(async () => {
      eventListener?.({ event: 'progress', progress_id: progressId, fraction: 0.4, stage: 'Diffusion step 4/10' });
    });
    expect(div.querySelector('[data-testid=retouch-progress-row]')?.textContent).toContain('Diffusion step 4/10');
    const cancelBtn = div.querySelector('[data-testid=retouch-cancel]') as HTMLButtonElement;
    await act(async () => cancelBtn.click());
    expect(cancelMock).toHaveBeenCalledWith('s1', progressId);

    await act(async () => {
      resolveApply({ op_id: 'r-smart', bbox: { x: 0, y: 0, w: 64, h: 64 }, backend_used: 'sd-worker', elapsed_ms: 10, cache_hit: false, applied_count: 1 });
    });

    const smartOp = sessionStore.getState().sidecar.retouch?.[0];
    expect(smartOp?.mode).toBe('smart');
    const regenBtn = div.querySelector(`[data-testid=retouch-op-regen-${smartOp!.id}]`) as HTMLButtonElement;
    expect(regenBtn).not.toBeNull();
    const prevSeed = smartOp!.seed;
    await act(async () => regenBtn.click());
    expect(retouchSyncMock).toHaveBeenCalledTimes(1);
    expect(sessionStore.getState().sidecar.retouch?.[0]?.seed).not.toBe(prevSeed);
  });

  it('shows active Fast/Smart mode badge and stroke tint on RetouchOverlay', async () => {
    await act(async () => {
      root.render(
        <RetouchOverlay
          left={0}
          top={0}
          width={400}
          height={300}
          geometry={{ crop: { x: 0, y: 0, width: 1, height: 1 }, angle: 0, quarterTurns: 0, flipH: false, flipV: false, aspect: 'free', lockedRatio: null, intendedSize: null }}
          sourceSize={{ width: 800, height: 600 }}
        />,
      );
    });
    const badge = div.querySelector('[data-testid=retouch-mode-badge]') as HTMLElement;
    expect(badge.textContent).toContain('Fast erase');
    expect(badge.className).toContain('is-fast');

    await act(async () => {
      sessionStore.setState({
        retouchDraft: { ...sessionStore.getState().retouchDraft, mode: 'smart', strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }] },
      });
    });
    expect(badge.textContent).toContain('Smart erase');
    expect(badge.textContent).toContain('1 stroke');
    expect(badge.className).toContain('is-smart');
  });

  it('paints without mutating sessionStore on every pointermove and commits decimated stroke on pointerup', async () => {
    await act(async () => {
      root.render(
        <RetouchOverlay
          left={0}
          top={0}
          width={400}
          height={300}
          geometry={{ crop: { x: 0, y: 0, width: 1, height: 1 }, angle: 0, quarterTurns: 0, flipH: false, flipV: false, aspect: 'free', lockedRatio: null, intendedSize: null }}
          sourceSize={{ width: 800, height: 600 }}
        />,
      );
    });
    sessionStore.setState({ retouchActive: true });
    const overlay = div.querySelector('[data-testid=retouch-overlay]') as HTMLDivElement;
    overlay.getBoundingClientRect = () => ({ left: 0, top: 0, width: 400, height: 300, right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}) });

    const pointer = { bubbles: true, pointerId: 1, pointerType: 'mouse' };
    let storeUpdatesDuringMove = 0;
    const unsub = sessionStore.subscribe(() => { storeUpdatesDuringMove += 1; });

    await act(async () => {
      overlay.dispatchEvent(new PointerEvent('pointerdown', { ...pointer, button: 0, buttons: 1, clientX: 40, clientY: 50 }));
      for (let i = 1; i <= 40; i++) {
        overlay.dispatchEvent(new PointerEvent('pointermove', { ...pointer, buttons: 1, clientX: 40 + i, clientY: 50 + i * 0.5 }));
      }
    });
    expect(storeUpdatesDuringMove).toBe(0);
    expect(sessionStore.getState().retouchDraft.strokes).toHaveLength(0);
    const cursor = div.querySelector('[data-testid=retouch-cursor]') as HTMLDivElement;
    expect(cursor.style.transform).toContain('translate3d(');

    await act(async () => {
      overlay.dispatchEvent(new PointerEvent('pointerup', { ...pointer, button: 0, buttons: 0, clientX: 80, clientY: 70 }));
    });
    unsub();

    const strokes = sessionStore.getState().retouchDraft.strokes;
    expect(strokes).toHaveLength(1);
    // 40 1-px moves were decimated down instead of storing all 41 points, while keeping endpoints.
    expect(strokes[0]!.points.length).toBeGreaterThan(2);
    expect(strokes[0]!.points.length).toBeLessThan(25);
  });
});
