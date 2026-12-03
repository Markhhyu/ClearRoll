import { beforeEach, describe, expect, it, vi } from 'vitest';

const m = vi.hoisted(() => ({ invoke: vi.fn(), native: true }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: m.invoke }));
vi.mock('../../host/transport', () => ({ inTauri: () => m.native }));
import { createTauriPackPort } from './tauriPacks';

beforeEach(() => { vi.clearAllMocks(); m.native = true; });

describe('tauri pack port', () => {
  it('installs from a path and returns the record', async () => {
    m.invoke.mockResolvedValue({ id: 'org.example.p', version: '1.0.0', kind: 'preset', name: 'P' });
    const result = await createTauriPackPort().install('C:/tmp/p.zip');
    expect(result.id).toBe('org.example.p');
    expect(m.invoke).toHaveBeenCalledWith('pack_install', { path: 'C:/tmp/p.zip' });
  });

  it('lists installed packs and removes one by id', async () => {
    m.invoke.mockResolvedValueOnce({ root: 'C:/Packs', packs: [{ id: 'org.example.p', version: '1.0.0' }] });
    const listing = await createTauriPackPort().list();
    expect(listing.packs).toHaveLength(1);
    await createTauriPackPort().uninstall('org.example.p');
    expect(m.invoke).toHaveBeenLastCalledWith('pack_uninstall', { id: 'org.example.p' });
  });

  it('is inert in the browser', async () => {
    m.native = false;
    expect((await createTauriPackPort().list()).packs).toEqual([]);
    await expect(createTauriPackPort().install('x.zip')).rejects.toThrow();
    expect(m.invoke).not.toHaveBeenCalled();
  });
});