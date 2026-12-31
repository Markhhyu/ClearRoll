import { beforeEach, expect, it, vi } from 'vitest';
import { createWindowCloseHandler } from './windowClose';

const fake = vi.hoisted(() => ({ prepare: vi.fn(), clean: vi.fn(), log: vi.fn() }));
vi.mock('../state/session', () => ({ prepareWindowClose: fake.prepare, canCloseWindow: fake.clean }));
vi.mock('../platform', () => ({ platform: () => ({ log: fake.log }) }));

beforeEach(() => {
  vi.resetAllMocks();
  fake.prepare.mockResolvedValue(true);
  fake.clean.mockReturnValue(true);
});

it('checks again if the document became dirty between resolving preparation and granting close', async () => {
  const close = createWindowCloseHandler();
  const event = { preventDefault: vi.fn() };
  const closing = close(event);
  fake.clean.mockReturnValue(false);
  await closing;
  expect(event.preventDefault).toHaveBeenCalledOnce();
  fake.clean.mockReturnValue(true);
  await close(event);
  expect(event.preventDefault).toHaveBeenCalledOnce();
});

it('prevents a second close while the first is waiting for a write', async () => {
  let finish!: (saved: boolean) => void;
  fake.prepare.mockReturnValueOnce(new Promise<boolean>(resolve => { finish = resolve; }));
  const close = createWindowCloseHandler();
  const first = { preventDefault: vi.fn() };
  const second = { preventDefault: vi.fn() };
  const pending = close(first);
  await close(second);
  expect(fake.prepare).toHaveBeenCalledOnce();
  expect(second.preventDefault).toHaveBeenCalledOnce();
  expect(fake.clean).not.toHaveBeenCalled();
  finish(true);
  await pending;
  expect(fake.clean).toHaveBeenCalledOnce();
  expect(first.preventDefault).not.toHaveBeenCalled();
});

it('prevents close on refusal or exception and releases the guard for retry', async () => {
  const close = createWindowCloseHandler();
  const event = { preventDefault: vi.fn() };
  fake.prepare.mockResolvedValueOnce(false).mockRejectedValueOnce(new Error('failed'));
  await close(event);
  expect(event.preventDefault).toHaveBeenCalledOnce();
  await close(event);
  expect(fake.log).toHaveBeenCalledWith('error', 'Error: failed');
  expect(event.preventDefault).toHaveBeenCalledTimes(2);
  await close(event);
  expect(fake.prepare).toHaveBeenCalledTimes(3);
  expect(event.preventDefault).toHaveBeenCalledTimes(2);
});
