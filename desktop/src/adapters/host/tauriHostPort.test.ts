import { expect, it, vi } from 'vitest';
import { newPair } from '@shared/pair';
import { createTauriHostPort } from './tauriHostPort';

const client = vi.hoisted(() => ({
  open: vi.fn(), openPair: vi.fn(), updatePair: vi.fn(), redecode: vi.fn(),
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
