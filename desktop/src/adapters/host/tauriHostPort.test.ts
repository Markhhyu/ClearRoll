import { expect, it, vi } from 'vitest';
import { newPair } from '@shared/pair';
import { createTauriHostPort } from './tauriHostPort';

const client = vi.hoisted(() => ({
  open: vi.fn(), openPair: vi.fn(), updatePair: vi.fn(), redecode: vi.fn(),
  thumbnail: vi.fn(), cancel: vi.fn(),
}));
vi.mock('../../host/client', () => ({ host: () => client }));

it('forwards the document process version to every source-session operation', async () => {
  const port = createTauriHostPort();
  const params = {};
  const decode = {};
  const pair = newPair('frames');

  await port.open('frame.raw', params, decode, 2);
  await port.openPair('frames/pair.spektrapair', params, pair, 2);
  await port.updatePair('pair', pair, params, 2);
  await port.redecode('frame', decode, 2);

  expect(client.open).toHaveBeenCalledWith('frame.raw', params, decode, 2);
  expect(client.openPair).toHaveBeenCalledWith('frames/pair.spektrapair', params, pair, 2);
  expect(client.updatePair).toHaveBeenCalledWith('pair', pair, params, 2);
  expect(client.redecode).toHaveBeenCalledWith('frame', decode, 2);
});

it('forwards the same request ID when opening and cancelling before a session exists', async () => {
  const port = createTauriHostPort();
  const id = 'library-detail-open-1';
  await port.open('frame.ARW', {}, { half_size: false }, 1, id);
  await port.cancel('', id);
  expect(client.open).toHaveBeenCalledWith('frame.ARW', {}, { half_size: false }, 1, id);
  expect(client.cancel).toHaveBeenCalledWith('', id);
});

it('forwards a navigation request ID when redecoding the current session', async () => {
  const port = createTauriHostPort();
  await port.redecode('frame', { half_size: true }, 2, 'navigation-2');
  expect(client.redecode).toHaveBeenCalledWith('frame', { half_size: true }, 2, 'navigation-2');
});

it('preserves the request ID for navigation thumbnails without tagging background work', async () => {
  const port = createTauriHostPort();
  client.thumbnail.mockResolvedValue({ width: 1, height: 1, data: new Uint8Array(4) });
  await port.thumbnail('frame.ARW', 512, true, 'navigation-3');
  await port.thumbnail('background.ARW', 256, true);
  expect(client.thumbnail).toHaveBeenCalledWith('frame.ARW', 512, true, 'navigation-3');
  expect(client.thumbnail).toHaveBeenCalledWith('background.ARW', 256, true);
});
