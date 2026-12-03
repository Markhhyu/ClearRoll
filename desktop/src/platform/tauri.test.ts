import { open } from '@tauri-apps/plugin-dialog';
import { beforeEach, expect, it, vi } from 'vitest';
import { tauriPlatform } from './tauri';

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn() }));

beforeEach(() => vi.resetAllMocks());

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
