// @vitest-environment jsdom
import React, { act, StrictMode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createSettingsStore, settingsStore } from '../state/settings';
import { StartupUpdateDialog } from './StartupUpdateDialog';
import { RELEASE_API } from './updateCheck';
import { downloadUpdate, useUpdate } from './updateFlow';
const native = vi.hoisted(() => ({ kind: 'tauri', appPaths: vi.fn(), openUrl: vi.fn(), downloadUpdate: vi.fn(),
  installUpdate: vi.fn(), closeWindow: vi.fn(), save: vi.fn(), exporting: false }));
vi.mock('../state/session', () => ({
  prepareWindowClose: native.save, sessionStore: { getState: () => ({ batchExporting: native.exporting }) },
}));
vi.mock('../platform', () => ({ platform: () => native }));
const request = vi.fn();
const releases = 'https://github.com/Markhhyu/ClearRoll/releases';
function response(version = '4.0.0') {
  const name = `ClearRoll-${version}-x64-setup.exe`;
  return new Response(JSON.stringify([{
    tag_name: 'v' + version, draft: false, prerelease: false, html_url: releases + '/tag/v' + version,
    assets: [{ name, size: 1000, state: 'uploaded', browser_download_url: releases + '/download/v' + version + '/' + name }],
  }]));
}

let root: Root, container: HTMLDivElement;
beforeEach(() => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('fetch', request);
  native.kind = 'tauri';
  native.exporting = false;
  native.save.mockResolvedValue(true);
  native.downloadUpdate.mockResolvedValue(false);
  useUpdate.setState(useUpdate.getInitialState(), true);
  native.appPaths.mockResolvedValue({ os: 'windows', version: '3.5.0' });
  native.openUrl.mockResolvedValue(undefined);
  request.mockImplementation(async () => response());
  settingsStore.setState({ checkUpdatesOnStartup: true, skippedUpdateVersion: '' });
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});
const launch = (blocked = false, key = 0) => act(async () => {
  root.render(<StrictMode><StartupUpdateDialog key={key} blocked={blocked} /></StrictMode>);
});
const dialog = () => document.querySelector('[role="dialog"]');
const click = (label: string) => act(async () => {
  [...dialog()!.querySelectorAll('button')].find(b => b.textContent === label)!.click();
});

it('downloads once in the background, waits for confirmation, and saves before launching', async () => {
  let finish!: (ready: boolean) => void;
  native.downloadUpdate.mockImplementation((_version, cached, progress) => {
    if (cached) return Promise.resolve(false);
    progress(37);
    return new Promise(resolve => { finish = resolve; });
  });
  await launch(true);
  expect(request).toHaveBeenCalledExactlyOnceWith(RELEASE_API, expect.objectContaining({ credentials: 'omit' }));
  expect(dialog()).toBeNull();
  await launch();
  expect(dialog()?.textContent).toContain('3.5.0');
  expect(native.downloadUpdate).toHaveBeenCalledExactlyOnceWith('4.0.0', true, expect.any(Function));
  await click('Download now');
  expect(dialog()).toBeNull();
  expect(document.body.textContent).toContain('37%');
  await act(async () => { void downloadUpdate('4.0.0'); });
  expect(native.downloadUpdate).toHaveBeenCalledTimes(2);
  await act(async () => finish(true));
  expect(dialog()?.textContent).toContain('4.0.0');
  expect(native.installUpdate).not.toHaveBeenCalled();
  await click('Update now');
  expect(native.save).toHaveBeenCalledOnce();
  expect(native.installUpdate).toHaveBeenCalledExactlyOnceWith('4.0.0');
  expect(native.closeWindow).toHaveBeenCalledOnce();
  expect(native.openUrl).not.toHaveBeenCalled();
});

it('offers a verified cache again and protects exports and unsaved edits', async () => {
  native.downloadUpdate.mockResolvedValue(true);
  await launch();
  expect(document.activeElement?.textContent).toBe('Install later');
  await click('Install later');
  expect(dialog()).toBeNull();
  expect(useUpdate.getState().phase).toBe('ready');
  await act(async () => useUpdate.setState({ prompt: true }));
  native.exporting = true;
  await click('Update now');
  expect(native.save).not.toHaveBeenCalled();
  native.exporting = false;
  native.save.mockResolvedValueOnce(false);
  await click('Update now');
  expect(native.installUpdate).not.toHaveBeenCalled();
  expect(native.closeWindow).not.toHaveBeenCalled();
  native.installUpdate.mockRejectedValueOnce('launch');
  await click('Update now');
  expect(native.closeWindow).not.toHaveBeenCalled();
  expect(dialog()?.querySelector('[role="alert"]')).not.toBeNull();
  await click('Update now');
  expect(native.closeWindow).toHaveBeenCalledOnce();
  expect(native.downloadUpdate).toHaveBeenCalledOnce();
});

it('waits for the save result and keeps a verified download when saving throws', async () => {
  native.appPaths.mockResolvedValue({ os: 'windows', version: '4.0.2' });
  request.mockResolvedValue(response('4.1.0'));
  native.downloadUpdate.mockResolvedValue(true);
  let finishSave!: (saved: boolean) => void;
  let rejectSave!: (error: Error) => void;
  native.save.mockImplementationOnce(() => new Promise((resolve, reject) => {
    finishSave = resolve;
    rejectSave = reject;
  }));
  await launch();
  await click('Update now');
  expect(native.save).toHaveBeenCalledOnce();
  expect(native.installUpdate).not.toHaveBeenCalled();
  expect(native.closeWindow).not.toHaveBeenCalled();
  expect([...dialog()!.querySelectorAll('button')].every(button => button.disabled)).toBe(true);
  await act(async () => rejectSave(new Error('save service unavailable')));
  expect(dialog()?.querySelector('[role="alert"]')?.textContent).toContain('Couldn’t save edits');
  expect(useUpdate.getState().phase).toBe('ready');
  expect(native.installUpdate).not.toHaveBeenCalled();
  expect(native.closeWindow).not.toHaveBeenCalled();
  native.save.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve; }));
  await click('Update now');
  expect(native.installUpdate).not.toHaveBeenCalled();
  await act(async () => finishSave(true));
  expect(native.installUpdate).toHaveBeenCalledExactlyOnceWith('4.1.0');
  expect(native.closeWindow).toHaveBeenCalledOnce();
  expect(native.downloadUpdate).toHaveBeenCalledExactlyOnceWith('4.1.0', true, expect.any(Function));
});

it('keeps the app open when an export starts while saving or handing off', async () => {
  native.downloadUpdate.mockResolvedValue(true);
  await launch();
  native.save.mockImplementationOnce(async () => { native.exporting = true; return true; });
  await click('Update now');
  expect(native.installUpdate).not.toHaveBeenCalled();
  native.exporting = false;
  native.installUpdate.mockImplementationOnce(async () => { native.exporting = true; });
  await click('Update now');
  expect(native.closeWindow).not.toHaveBeenCalled();
  expect(dialog()).toBeNull();
});

it('never offers to install a corrupt download, including a changed file at confirmation', async () => {
  await launch();
  native.downloadUpdate.mockRejectedValueOnce('integrity');
  await click('Download now');
  expect(dialog()?.querySelector('[role="alert"]')).not.toBeNull();
  expect(native.installUpdate).not.toHaveBeenCalled();
  native.downloadUpdate.mockResolvedValueOnce(true);
  await click('Retry download');
  native.installUpdate.mockRejectedValueOnce('integrity');
  await click('Update now');
  expect(native.closeWindow).not.toHaveBeenCalled();
  expect(useUpdate.getState().phase).toBe('failed');
  expect(dialog()?.textContent).toContain('Retry download');
});
it('reminds on the next launch and persists a skip only for that version', async () => {
  await launch();
  await click('Remind me later');
  await launch();
  expect(dialog()).toBeNull();
  await launch(false, 1);
  await click('Skip this version');
  expect(createSettingsStore(localStorage).getState().skippedUpdateVersion).toBe('4.0.0');
  await launch(false, 2);
  expect(dialog()).toBeNull();
  request.mockResolvedValueOnce(response('4.0.1'));
  await launch(false, 3);
  expect(dialog()?.textContent).toContain('4.0.1');
});

it('never contacts GitHub in a browser, on Linux or with startup checks disabled', async () => {
  native.kind = 'browser';
  await launch();
  native.kind = 'tauri';
  native.appPaths.mockResolvedValueOnce({ os: 'linux', version: '3.5.0' });
  await launch(false, 1);
  settingsStore.setState({ checkUpdatesOnStartup: false });
  await launch(false, 2);
  expect(request).not.toHaveBeenCalled();
});

it('discards an in-flight offer after opt-out and does not start a new check on opt-in', async () => {
  let finish!: (result: Response) => void;
  request.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  await launch();
  await act(async () => settingsStore.getState().set('checkUpdatesOnStartup', false));
  await act(async () => finish(response()));
  await act(async () => settingsStore.getState().set('checkUpdatesOnStartup', true));
  expect(dialog()).toBeNull();
  expect(request).toHaveBeenCalledOnce();
});

it('keeps current, offline, rate-limited and unavailable launches quiet', async () => {
  request.mockResolvedValueOnce(response('3.5.0')).mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(new Response('', { status: 429 })).mockResolvedValueOnce(new Response('[]'));
  for (let i = 0; i < 4; i++) {
    await launch(false, i);
    expect(dialog()).toBeNull();
  }
  native.appPaths.mockRejectedValueOnce(new Error('app info unavailable'));
  await launch(false, 4);
  expect(dialog()).toBeNull();
  expect(request).toHaveBeenCalledTimes(4);
});

it('keeps the official release opener scoped to ClearRoll tag pages', async () => {
  const capabilities = await import('../../src-tauri/capabilities/default.json');
  expect(capabilities.default.permissions).toContainEqual({
    identifier: 'opener:allow-open-url', allow: [{ url: releases + '/tag/*' }],
  });
});

it('allows Escape without downloading, skipping or installing', async () => {
  await launch();
  expect(document.activeElement?.textContent).toBe('Remind me later');
  await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); });
  expect(dialog()).toBeNull();
  expect(settingsStore.getState().skippedUpdateVersion).toBe('');
  expect(native.downloadUpdate).toHaveBeenCalledExactlyOnceWith('4.0.0', true, expect.any(Function));
  expect(native.installUpdate).not.toHaveBeenCalled();
});
