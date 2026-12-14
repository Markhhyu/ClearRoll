// @vitest-environment jsdom
import React, { act, StrictMode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createSettingsStore, settingsStore } from '../state/settings';
import { StartupUpdateDialog } from './StartupUpdateDialog';
import { RELEASE_API } from './updateCheck';

const native = vi.hoisted(() => ({ kind: 'tauri', appPaths: vi.fn(), openUrl: vi.fn() }));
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

let root: Root;
beforeEach(() => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('fetch', request);
  native.kind = 'tauri';
  native.appPaths.mockResolvedValue({ os: 'windows', version: '3.5.0' });
  native.openUrl.mockResolvedValue(undefined);
  request.mockImplementation(async () => response());
  settingsStore.setState({ checkUpdatesOnStartup: true, skippedUpdateVersion: '' });
  root = createRoot(document.createElement('div'));
});
afterEach(async () => {
  await act(async () => root.unmount());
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

it('checks once under StrictMode, defers behind other dialogs and opens only on request', async () => {
  await launch(true);
  expect(request).toHaveBeenCalledExactlyOnceWith(RELEASE_API, expect.objectContaining({ credentials: 'omit' }));
  expect(dialog()).toBeNull();
  await launch();
  expect(dialog()?.textContent).toContain('3.5.0');
  expect(dialog()?.textContent).toContain('4.0.0');
  expect(native.openUrl).not.toHaveBeenCalled();
  await click('Go to download');
  expect(native.openUrl).toHaveBeenCalledExactlyOnceWith(releases + '/tag/v4.0.0');
  expect(dialog()).toBeNull();
  await launch();
  expect(request).toHaveBeenCalledOnce();
  expect(dialog()).toBeNull();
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

it('keeps the dialog dismissible when the browser fails and lets Escape close it', async () => {
  native.openUrl.mockRejectedValueOnce(new Error('no browser'));
  await launch();
  expect(document.activeElement?.textContent).toBe('Remind me later');
  await click('Go to download');
  expect(dialog()?.querySelector('[role="alert"]')).not.toBeNull();
  await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); });
  expect(dialog()).toBeNull();
  expect(settingsStore.getState().skippedUpdateVersion).toBe('');
});
