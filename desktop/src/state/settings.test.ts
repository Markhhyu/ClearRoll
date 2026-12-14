// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { createSettingsStore, loadSettings, RECENT_FOLDERS_MAX, SETTINGS_DEFAULT, withRecentFolder } from './settings';

describe('new photo defaults', () => {
  it('restores the export memory defaults when saved budgets are unsafe or malformed', () => {
    const loaded = loadSettings(memory({ 'ui2.settings': JSON.stringify({ renderGpuBudgetGiB: -1, renderHostBudgetGiB: 32.5 }) }));
    expect(loaded).toMatchObject({ renderGpuBudgetGiB: 4, renderHostBudgetGiB: 6 });
    const configured = loadSettings(memory({ 'ui2.settings': JSON.stringify({ renderGpuBudgetGiB: 8, renderHostBudgetGiB: 12 }) }));
    expect(configured).toMatchObject({ renderGpuBudgetGiB: 8, renderHostBudgetGiB: 12 });
  });

  it('keeps enlarged library thumbnails on restart and rejects invalid sizes', () => {
    const load = (size: number) => loadSettings({ getItem: () => JSON.stringify({ libraryThumbSize: size }) }).libraryThumbSize;
    for (const size of [96, 156, 240, 380, 512]) expect(load(size)).toBe(size);
    for (const size of [95, 220.5, 513]) expect(load(size)).toBe(SETTINGS_DEFAULT.libraryThumbSize);
  });

  it('migrates a missing or malformed library scope to unset', () => {
    expect(loadSettings({ getItem: () => '{}' }).libraryScope).toBe('');
    expect(loadSettings({ getItem: () => JSON.stringify({ libraryScope: 42 }) }).libraryScope).toBe('');
    expect(loadSettings({ getItem: () => JSON.stringify({ libraryScope: 'folder:D:/Photos' }) }).libraryScope).toBe('folder:D:/Photos');
  });

  it('migrates older settings without changing their existing preferences', () => {
    const loaded = loadSettings({ getItem: () => JSON.stringify({ language: 'simplifiedChinese', previewLongEdge: 1920 }) });
    expect(loaded).toMatchObject({ language: 'simplifiedChinese', previewLongEdge: 1920,
      newPhotoFilmStock: SETTINGS_DEFAULT.newPhotoFilmStock, newPhotoPrintStock: SETTINGS_DEFAULT.newPhotoPrintStock });
    expect(loaded.instantCardVisible).toBe(true);
    expect(loaded.instantDevelopment).toBe(1);
    expect(loaded.instantGloss).toBe(0.35);
    expect(loaded.instantPaper).toBe('auto');
    expect(loaded.instantCaptionDate).toBe(true);
    expect(loaded.instantCaptionFilm).toBe(true);
    expect(loaded.instantCaptionShutter).toBe(true);
    expect(loaded.instantCaptionAperture).toBe(true);
    expect(loaded.instantCaptionIso).toBe(true);
    expect(loaded.instantCaptionDateStyle).toBe('space');
    expect(loadSettings({ getItem: () => '{"newPhotoFilmStock":null,"newPhotoPrintStock":42}' })).toMatchObject({
      newPhotoFilmStock: SETTINGS_DEFAULT.newPhotoFilmStock, newPhotoPrintStock: SETTINGS_DEFAULT.newPhotoPrintStock,
    });
  });

  it('clamps a broken development or gloss value instead of exporting it', () => {
    const loaded = loadSettings(memory({ 'ui2.settings': JSON.stringify({ instantDevelopment: 1.4, instantGloss: -0.2, instantPaper: 'no-such-border', instantCaptionDateStyle: 'no-such-style' }) }));
    expect(loaded.instantDevelopment).toBe(SETTINGS_DEFAULT.instantDevelopment);
    expect(loaded.instantGloss).toBe(SETTINGS_DEFAULT.instantGloss);
    expect(loaded.instantPaper).toBe(SETTINGS_DEFAULT.instantPaper);
    expect(loaded.instantCaptionDateStyle).toBe(SETTINGS_DEFAULT.instantCaptionDateStyle);
  });

  it('persists and reloads a preferred stock pair using an isolated settings store', async () => {
    const documents = new Map<string, string>();
    const storage = { getItem: (key: string) => documents.get(key) ?? null, setItem: (key: string, value: string) => { documents.set(key, value); } };
    const store = createSettingsStore(storage);
    store.getState().set('newPhotoFilmStock', 'kodak_gold_200');
    store.getState().set('newPhotoPrintStock', 'kodak_2383');
    await Promise.resolve();
    expect(createSettingsStore(storage).getState()).toMatchObject({ newPhotoFilmStock: 'kodak_gold_200', newPhotoPrintStock: 'kodak_2383' });
  });

  it('remembers a hidden instant card across a reload', async () => {
    const documents = new Map<string, string>();
    const storage = { getItem: (key: string) => documents.get(key) ?? null, setItem: (key: string, value: string) => { documents.set(key, value); } };
    const store = createSettingsStore(storage);
    store.getState().set('instantCardVisible', false);
    await Promise.resolve();
    expect(createSettingsStore(storage).getState().instantCardVisible).toBe(false);
  });

  it('remembers a paper border across a reload', async () => {
    const documents = new Map<string, string>();
    const storage = { getItem: (key: string) => documents.get(key) ?? null, setItem: (key: string, value: string) => { documents.set(key, value); } };
    const store = createSettingsStore(storage);
    store.getState().set('instantPaper', 'black');
    await Promise.resolve();
    expect(createSettingsStore(storage).getState().instantPaper).toBe('black');
  });

  it('defaults to the clean light theme, persists changes and sanitises unknown values', async () => {
    expect(SETTINGS_DEFAULT.theme).toBe('light');
    expect(loadSettings(memory({ 'ui2.settings': JSON.stringify({ theme: 'neon' }) })).theme).toBe('light');
    const storage = memory();
    const store = createSettingsStore(storage);
    store.getState().set('theme', 'paper');
    await Promise.resolve();
    expect(createSettingsStore(storage).getState().theme).toBe('paper');
    store.getState().set('theme', 'dark');
    await Promise.resolve();
    expect(createSettingsStore(storage).getState().theme).toBe('dark');
  });

  it('defaults canvas surround to dark-gray, sanitises unknown values, and persists changes', async () => {
    expect(SETTINGS_DEFAULT.canvasSurround).toBe('dark-gray');
    expect(loadSettings(memory({ 'ui2.settings': JSON.stringify({ canvasSurround: 'checkerboard' }) })).canvasSurround).toBe('dark-gray');
    const storage = memory();
    const store = createSettingsStore(storage);
    store.getState().set('canvasSurround', 'mid-gray');
    await Promise.resolve();
    expect(createSettingsStore(storage).getState().canvasSurround).toBe('mid-gray');
    store.getState().set('canvasSurround', 'follow');
    await Promise.resolve();
    expect(createSettingsStore(storage).getState().canvasSurround).toBe('follow');
  });

  it('remembers which foot fields are on and the date style', async () => {
    const documents = new Map<string, string>();
    const storage = { getItem: (key: string) => documents.get(key) ?? null, setItem: (key: string, value: string) => { documents.set(key, value); } };
    const store = createSettingsStore(storage);
    store.getState().set('instantCaptionFilm', false);
    store.getState().set('instantCaptionDateStyle', 'dot');
    await Promise.resolve();
    const reloaded = createSettingsStore(storage).getState();
    expect(reloaded.instantCaptionFilm).toBe(false);
    expect(reloaded.instantCaptionDateStyle).toBe('dot');
  });
});

function memory(seed: Record<string, string> = {}) {
  const m = new Map(Object.entries(seed));
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
}

describe('recent folders', () => {
  it('puts the newest folder first, once, and keeps the list short', () => {
    let recent: string[] = [];
    for (let i = 0; i < RECENT_FOLDERS_MAX + 3; i++) recent = withRecentFolder(recent, `/photos/roll ${i}`);
    expect(recent).toHaveLength(RECENT_FOLDERS_MAX);
    expect(recent[0]).toBe(`/photos/roll ${RECENT_FOLDERS_MAX + 2}`);
    expect(withRecentFolder(recent, '/photos/roll 5')[0]).toBe('/photos/roll 5');
    expect(withRecentFolder(recent, '/photos/roll 5').filter((p) => p === '/photos/roll 5')).toHaveLength(1);
  });
  it('treats slashes, a trailing separator and Windows letter case as the same folder', () => {
    expect(withRecentFolder(['D:\\Photos\\Roll'], 'd:/photos/roll/')).toEqual(['d:/photos/roll/']);
    expect(withRecentFolder(['/home/me/Roll'], '/home/me/roll')).toEqual(['/home/me/roll', '/home/me/Roll']);
  });
  it('loads only non-empty strings from storage and caps the list', () => {
    const stored = { recentFolders: ['D:/a', 3, '', null, ...Array.from({ length: 20 }, (_, i) => `D:/r${i}`)] };
    const s = loadSettings(memory({ 'ui2.settings': JSON.stringify(stored) }));
    expect(s.recentFolders).toHaveLength(RECENT_FOLDERS_MAX);
    expect(s.recentFolders.slice(0, 2)).toEqual(['D:/a', 'D:/r0']);
    expect(loadSettings(memory({ 'ui2.settings': JSON.stringify({ recentFolders: 'D:/a' }) })).recentFolders).toEqual([]);
  });
  it('persists through the store', async () => {
    const storage = memory();
    const store = createSettingsStore(storage);
    store.getState().set('recentFolders', ['D:/a']);
    await Promise.resolve();
    expect(JSON.parse(storage.getItem('ui2.settings')!).recentFolders).toEqual(['D:/a']);
    expect(loadSettings(storage).recentFolders).toEqual(['D:/a']);
  });
});

describe('the module store', () => {
  it('loads what is stored when the module initialises', async () => {
    window.localStorage.setItem('ui2.settings', JSON.stringify({ interfaceScale: 130, recentFolders: ['D:/a'] }));
    vi.resetModules();
    const fresh = await import('./settings');
    expect(fresh.settingsStore.getState().interfaceScale).toBe(130);
    expect(fresh.settingsStore.getState().recentFolders).toEqual(['D:/a']);
    window.localStorage.removeItem('ui2.settings');
  });

  it('sanitizes and persists AI runtime EP and idle VRAM settings', async () => {
    const bad = loadSettings(memory({ 'ui2.settings': JSON.stringify({ aiEpPreference: 'vulkan-bogus', aiIdleTimeoutSecs: -5, aiSmartCliPath: 123 }) }));
    expect(bad.aiEpPreference).toBe('auto');
    expect(bad.aiIdleTimeoutSecs).toBe(120);
    expect(bad.aiSmartCliPath).toBe('');
    expect(bad.aiSmartModelPath).toBe('');

    const storage = memory();
    const store = createSettingsStore(storage);
    store.getState().set('aiEpPreference', 'dml');
    store.getState().set('aiIdleTimeoutSecs', 0);
    store.getState().set('aiSmartModelPath', 'D:/models/powerpaint.gguf');
    await Promise.resolve();
    const reloaded = createSettingsStore(storage).getState();
    expect(reloaded.aiEpPreference).toBe('dml');
    expect(reloaded.aiIdleTimeoutSecs).toBe(0);
    expect(reloaded.aiSmartModelPath).toBe('D:/models/powerpaint.gguf');
  });
});
