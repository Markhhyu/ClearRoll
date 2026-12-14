// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
const mocks = vi.hoisted(() => ({ downloadUpdate: vi.fn(), invoke: vi.fn(), cache: vi.fn(), clear: vi.fn(), configure: vi.fn(), report: vi.fn(), aiStatus: vi.fn(), aiUnload: vi.fn(), pickFolder: vi.fn(), directory: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: mocks.invoke }));
vi.mock('../ports/host', () => ({ hostPort: () => ({ memoryReport: mocks.report, aiRuntimeStatus: mocks.aiStatus, aiUnload: mocks.aiUnload }) }));
vi.mock('../state/displayCache', () => ({ displayCacheStatus: mocks.cache, clearDisplayCache: mocks.clear, configureDisplayCache: mocks.configure, setDisplayCacheDirectory: mocks.directory }));
vi.mock('../platform', () => ({ platform: () => ({
  kind: 'tauri', downloadUpdate: mocks.downloadUpdate,
  reveal: vi.fn(), openUrl: vi.fn(), pickFolder: mocks.pickFolder,
  agentAccessGet: () => mocks.invoke('agent_access_get'),
  agentAccessSet: (enabled: boolean) => mocks.invoke('agent_access_set', { enabled }),
  agentCliInstall: () => mocks.invoke('agent_cli_install'),
  agentCliUninstall: () => mocks.invoke('agent_cli_uninstall'),
}) }));
vi.mock('../controls/controls', () => ({ ToggleRow: (p: { label: string; disabled: boolean; on: boolean; onChange: (v: boolean) => void }) =>
  <button disabled={p.disabled} aria-pressed={p.on} onClick={() => p.onChange(!p.on)}>{p.label}</button> }));
import { AgentsSettings, MemorySettings, UpdateSettings, formatBytes } from './SettingsPages';
import { settingsStore } from '../state/settings';
import { useUpdate } from './updateFlow';
let root: Root, div: HTMLDivElement;
beforeEach(() => {
  vi.stubGlobal('React', React); vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true); vi.clearAllMocks();
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
});
afterEach(async () => { await act(async () => root.unmount()); div.remove(); vi.unstubAllGlobals(); });
const button = (text: string) => [...div.querySelectorAll('button')].find((b) => b.textContent === text)!;
it('distinguishes a loading native cache from unavailable browser support', async () => {
  let finish!: (value: unknown) => void;
  mocks.report.mockResolvedValue({ total_bytes: 0 });
  mocks.cache.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  await act(async () => root.render(<MemorySettings />));
  expect(div.textContent).toContain('Loading display cache…');
  expect(div.textContent).not.toContain('Available in the desktop application.');
  await act(async () => finish({ bytes: 0, cap_bytes: 16 * 1024 ** 3, entries: 0, path: 'D:/cache' }));
  expect(div.textContent).not.toContain('Loading display cache…');
  expect(button('Clear display cache').disabled).toBe(false);
});
it('shows native agent settings loading, then explains a command failure', async () => {
  let fail!: (reason: unknown) => void;
  mocks.invoke.mockImplementation(() => new Promise((_resolve, reject) => { fail = reject; }));
  await act(async () => root.render(<AgentsSettings />));
  expect(div.textContent).toContain('Loading local tool settings…');
  expect(div.textContent).not.toContain('Available in the desktop application.');
  expect(button('Allow local command line and agent access').disabled).toBe(true);
  await act(async () => fail(new Error('permission settings unavailable')));
  expect(div.textContent).toContain('Could not load local tool settings.');
  expect(div.querySelector('[role="alert"]')?.textContent).toContain('permission settings unavailable');
  expect(div.textContent).not.toContain('Loading local tool settings…');
});
it('explains why the update check is temporarily disabled while app information loads', async () => {
  await act(async () => root.render(<UpdateSettings />));
  expect(button('Loading app version…').disabled).toBe(true);
  await act(async () => root.render(<UpdateSettings version="1.3.1" os="windows" />));
  expect(button('Check for ClearRoll updates').disabled).toBe(false);
});
it('lets Windows users disable startup checks without disabling manual checks', async () => {
  await act(async () => root.render(<UpdateSettings version="3.5.0" os="windows" />));
  const toggle = button('Check for updates on startup');
  expect(toggle.getAttribute('aria-pressed')).toBe('true');
  await act(async () => toggle.click());
  expect(settingsStore.getState().checkUpdatesOnStartup).toBe(false);
  expect(button('Check for ClearRoll updates').disabled).toBe(false);
  await act(async () => toggle.click());
});
it('finds an already verified installer on a manual check without starting installation', async () => {
  const rootUrl = 'https://github.com/Markhhyu/ClearRoll/releases';
  const name = 'ClearRoll-4.0.0-x64-setup.exe';
  vi.stubGlobal('fetch', async () => new Response(JSON.stringify([{
    tag_name: 'v4.0.0', html_url: rootUrl + '/tag/v4.0.0', draft: false, prerelease: false,
    assets: [{ name, state: 'uploaded', size: 123, browser_download_url: rootUrl + '/download/v4.0.0/' + name }],
  }])));
  mocks.downloadUpdate.mockResolvedValue(true);
  const resume = vi.fn();
  await act(async () => root.render(<UpdateSettings version="3.5.0" os="windows" onTransfer={resume} />));
  await act(async () => button('Check for ClearRoll updates').click());
  expect(mocks.downloadUpdate).toHaveBeenCalledExactlyOnceWith('4.0.0', true, expect.any(Function));
  expect(useUpdate.getState().prompt).toBe(false);
  await act(async () => button('Install ClearRoll 4.0.0…').click());
  expect(resume).toHaveBeenCalledOnce();
  expect(useUpdate.getState()).toMatchObject({ phase: 'ready', prompt: true });
  await act(async () => useUpdate.setState(useUpdate.getInitialState(), true));
});
it('shows real ledger values and only clears the preview disk cache', async () => {
  mocks.report.mockResolvedValue({ total_bytes: 2 * 1024 ** 3, suspended_bytes: 1024 ** 3, persistent: { source_bytes: 256 * 1024 ** 2 } });
  mocks.cache.mockResolvedValue({ bytes: 512 * 1024 ** 2, cap_bytes: 16 * 1024 ** 3, entries: 3, max_entry_bytes: 64 * 1024 ** 2, path: 'D:/cache' });
  await act(async () => root.render(<MemorySettings />));
  expect(div.textContent).toContain('2.00 GiB'); expect(div.textContent).toContain('256.0 MiB');
  await act(async () => button('Clear display cache').click());
  expect(mocks.clear).toHaveBeenCalledOnce(); expect(mocks.configure).not.toHaveBeenCalled();
  expect(formatBytes(Number.NaN)).toBe('—');
});
it('uses the folder picker and can restore the default when the selected drive is unavailable', async () => {
  const initial = { bytes: 0, cap_bytes: 2 * 1024 ** 3, entries: 0, path: 'C:/Frames-v1', custom: false, error: null };
  mocks.report.mockResolvedValue({});
  mocks.cache.mockResolvedValue(initial);
  mocks.pickFolder.mockResolvedValueOnce(null).mockResolvedValueOnce('D:/Photos');
  mocks.directory.mockImplementation(async (folder: string | null) => {
    mocks.cache.mockResolvedValue(folder === null ? initial : {
      ...initial, path: 'D:/Photos/ClearRoll-Frames-v1', custom: true, error: 'Drive unavailable',
    });
  });
  await act(async () => root.render(<MemorySettings />));
  await act(async () => button('Choose folder…').click());
  expect(mocks.directory).not.toHaveBeenCalled();
  await act(async () => button('Choose folder…').click());
  expect(mocks.directory).toHaveBeenCalledWith('D:/Photos');
  expect(div.textContent).toContain('D:/Photos/ClearRoll-Frames-v1');
  expect(div.textContent).toContain('Drive unavailable');
  expect(button('Clear display cache').disabled).toBe(true);
  await act(async () => button('Restore default folder').click());
  expect(mocks.directory).toHaveBeenCalledWith(null);
  expect(div.textContent).toContain('C:/Frames-v1');
  expect(button('Restore default folder')).toBeUndefined();
});
it('keeps agent access off until the user toggles it and displays missing packaged runtime', async () => {
  const state = { enabled: false, runtime_available: false, executable: 'D:/owned/clearroll.cmd', command: '', mcp_config: {} };
  mocks.invoke.mockImplementation(async (name, args) => name === 'agent_access_set' ? { ...state, enabled: args.enabled } : state);
  await act(async () => root.render(<AgentsSettings />));
  expect(mocks.invoke).toHaveBeenCalledWith('agent_access_get');
  expect(mocks.invoke).not.toHaveBeenCalledWith('agent_access_set', expect.anything());
  expect(button('Install command').disabled).toBe(true);
  expect(div.textContent).toContain('does not include the agent runtime');
  await act(async () => button('Allow local command line and agent access').click());
  expect(mocks.invoke).toHaveBeenCalledWith('agent_access_set', { enabled: true });
  expect(button('Allow local command line and agent access').getAttribute('aria-pressed')).toBe('true');
});

it('displays local AI runtime ledger and unloads AI VRAM on click', async () => {
  mocks.report.mockResolvedValue({ total_bytes: 0 });
  mocks.cache.mockResolvedValue({ bytes: 0, cap_bytes: 16 * 1024 ** 3, entries: 0, path: 'D:/cache' });
  mocks.aiStatus.mockResolvedValue({
    ort_loaded: true,
    idle_timeout_secs: 120,
    ep_preference: 'dml',
    available_providers: ['DmlExecutionProvider', 'CPUExecutionProvider'],
    device_id: 0,
    intra_threads: 0,
    tasks: {
      'inpaint-fast': { configured: true, loaded: true, available: true, backend: 'onnx', provider: 'DmlExecutionProvider', status: 'loaded' },
    },
    smart_worker: { configured: true, running: true, status: 'running' },
  });
  mocks.aiUnload.mockResolvedValue({
    unloaded: 1,
    ai: {
      ort_loaded: true,
      idle_timeout_secs: 120,
      ep_preference: 'dml',
      available_providers: ['DmlExecutionProvider', 'CPUExecutionProvider'],
      device_id: 0,
      intra_threads: 0,
      tasks: {
        'inpaint-fast': { configured: true, loaded: false, available: true, backend: 'onnx', provider: 'none', status: 'standby' },
      },
      smart_worker: { configured: true, running: false, status: 'stopped' },
    },
  });
  await act(async () => root.render(<MemorySettings />));
  expect(div.querySelector('[data-testid=ai-memory-group]')?.textContent).toContain('DmlExecutionProvider');
  expect(div.querySelector('[data-testid=ai-memory-ledger]')?.textContent).toContain('Resident in memory');
  await act(async () => (div.querySelector('[data-testid=ai-unload-now]') as HTMLButtonElement).click());
  expect(mocks.aiUnload).toHaveBeenCalledOnce();
  expect(div.querySelector('[data-testid=ai-memory-ledger]')?.textContent).toContain('Idle / stopped');
});
