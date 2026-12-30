import { open } from '@tauri-apps/plugin-dialog';
import { invoke } from '@tauri-apps/api/core';
import { beforeEach, expect, it, vi } from 'vitest';
import { tauriPlatform } from './tauri';

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }));

beforeEach(() => vi.resetAllMocks());

it('keeps plain reads and proof revisions on a separate, non-migrating command', async () => {
  const api = tauriPlatform();
  const image = 'negative.tif';
  await api.sidecarLoad(image);
  await api.sidecarSnapshot!(image, 'preview');
  await api.sidecarSnapshot!(image, 'edit');
  expect(vi.mocked(invoke).mock.calls).toEqual([
    ['sidecar_preview', { image }], ['sidecar_preview', { image, snapshot: true }],
    ['sidecar_load', { image, snapshot: true }],
  ]);
});

it('never retries an unreadable preview through the migrating editor command', async () => {
  const api = tauriPlatform();
  vi.mocked(invoke).mockRejectedValue(new Error('no preview'));
  await expect(api.sidecarLoad('photo')).rejects.toThrow('no preview');
  await expect(api.sidecarSnapshot!('photo', 'preview')).rejects.toThrow('no preview');
  expect(vi.mocked(invoke).mock.calls.map(([name]) => name)).toEqual(['sidecar_preview', 'sidecar_preview']);
});

it('uses a single ZIP archive picker for content packs', async () => {
  vi.mocked(open).mockResolvedValueOnce('C:/Packs/film.ZIP');
  await expect(tauriPlatform().pickPackArchive('Install content pack')).resolves.toBe('C:/Packs/film.ZIP');
  expect(open).toHaveBeenCalledWith({
    multiple: false, title: 'Install content pack',
    filters: [{ name: 'ZIP', extensions: ['zip', 'ZIP'] }],
  });
});

it('keeps the photograph picker separate and multi-select', async () => {
  vi.mocked(open).mockResolvedValueOnce(['C:/Photos/frame.ARW']);
  await expect(tauriPlatform().pickFiles('Open photographs')).resolves.toEqual(['C:/Photos/frame.ARW']);
  expect(open).toHaveBeenCalledWith(expect.objectContaining({
    multiple: true, filters: expect.arrayContaining([
      expect.objectContaining({ name: 'Photographs', extensions: expect.arrayContaining(['arw', 'ARW']) }),
    ]),
  }));
});
