import { beforeEach, describe, expect, it, vi } from 'vitest';

import { encodeFrame } from '../../shared/framing';

const m = vi.hoisted(() => ({ invoke: vi.fn(), native: true }));
vi.mock('@tauri-apps/api/core', () => ({
  invoke: m.invoke,
  Channel: class { onmessage: (data: unknown) => void = () => undefined; },
}));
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

  it('previews and removes exactly the selected version', async () => {
    m.invoke.mockResolvedValueOnce(['org.example.dependent']);
    const port = createTauriPackPort();
    expect(await port.uninstallImpact?.('org.example.p', '2.0.0')).toEqual(['org.example.dependent']);
    await port.uninstall('org.example.p', '2.0.0');
    expect(m.invoke.mock.calls).toEqual([
      ['pack_uninstall_impact', { id: 'org.example.p', version: '2.0.0' }],
      ['pack_uninstall', { id: 'org.example.p', version: '2.0.0' }],
    ]);
  });

  it('keeps activation, ignoring and repository selection separate', async () => {
    const port = createTauriPackPort();
    await port.setActive('org.example.p', null);
    await port.setActive('org.example.p', '1.0.0');
    await port.setIgnored('org.example.p', '2.0.0', true);
    await port.repositoryList();
    await port.repositoryInstall('org.example.p', '3.0.0');
    expect(m.invoke.mock.calls).toEqual([
      ['pack_set_active', { id: 'org.example.p', version: null }],
      ['pack_set_active', { id: 'org.example.p', version: '1.0.0' }],
      ['pack_set_ignored', { id: 'org.example.p', version: '2.0.0', ignored: true }],
      ['pack_repository_list'],
      ['pack_repository_install', { id: 'org.example.p', version: '3.0.0' }],
    ]);
  });

  it('forwards job progress for both install sources and cancels the same job id', async () => {
    const port = createTauriPackPort();
    const progress = vi.fn();
    const options = { operationId: 'install-12345678', onProgress: progress };
    const message = { stage: 'verifying', completed: 2, total: 3, cancellable: true };
    m.invoke.mockImplementation(async (command, args) => {
      if (command === 'pack_cancel_install') return 'accepted';
      expect(args.operationId).toBe(options.operationId);
      args.progress.onmessage(message);
      return { id: 'org.example.p', version: '1.0.0' };
    });
    await port.install('C:/tmp/p.zip', options);
    await port.repositoryInstall('org.example.p', '1.0.0', options);
    expect(progress.mock.calls).toEqual([[message], [message]]);
    expect(await port.cancelInstall?.(options.operationId)).toBe('accepted');
    expect(m.invoke).toHaveBeenLastCalledWith('pack_cancel_install', { operationId: options.operationId });
  });

  it('loads the pinned LUT and preserves signed and above-white samples', async () => {
    const ref = { id: 'org.example.lut', version: '1.0.0' };
    const meta = { ...ref, title: 'Test', size: 17, input: 'linear', output: 'srgb',
      domainMin: [-1, 0, 0], domainMax: [1, 1, 1] };
    const rgb = new Float32Array(17 ** 3 * 3);
    rgb.set([-0.5, 0.25, 1.5]);
    const frame = (header: unknown) => encodeFrame(header, new Uint8Array(rgb.buffer)).buffer;
    const port = createTauriPackPort();
    m.invoke.mockResolvedValueOnce(frame(meta));
    const table = await port.lut(ref);
    expect(m.invoke).toHaveBeenCalledWith('pack_lut', ref);
    expect(table.input).toBe('linear');
    expect([...table.rgb.slice(0, 3)]).toEqual([-0.5, 0.25, 1.5]);
    for (const invalid of [{ version: '2.0.0' }, { size: 33 }, { output: 'unknown' }, { domainMax: [1, 0, 1] }]) {
      m.invoke.mockResolvedValueOnce(frame({ ...meta, ...invalid }));
      await expect(port.lut(ref)).rejects.toThrow(/LUT/);
    }
  });

  it('is inert in the browser', async () => {
    m.native = false;
    expect((await createTauriPackPort().list()).packs).toEqual([]);
    expect(await createTauriPackPort().repositoryList()).toEqual({ configured: false, packs: [] });
    await expect(createTauriPackPort().install('x.zip')).rejects.toThrow();
    await expect(createTauriPackPort().lut({ id: 'org.example.lut', version: '1.0.0' })).rejects.toThrow();
    expect(m.invoke).not.toHaveBeenCalled();
  });
});