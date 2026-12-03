import { describe, expect, it } from 'vitest';
import { CommandError, CommandRegistry, type Capability, type CommandContext } from './commands';
import { createEventBus } from './events';
import type { HostPort } from '../ports/host';

function makeContext(capabilities: Capability[] = []): CommandContext {
  return { host: {} as HostPort, events: createEventBus(), capabilities: new Set(capabilities) };
}

function errorCode(fn: () => void): string | undefined {
  try {
    fn();
  } catch (error) {
    return error instanceof CommandError ? error.code : 'other';
  }
  return undefined;
}

describe('CommandRegistry', () => {
  it('runs a registered command with its arguments', async () => {
    const registry = new CommandRegistry();
    registry.register<{ value: number }, number>({
      id: 'demo.add',
      summary: 'add one',
      async run(ctx, args) {
        void ctx;
        return args.value + 1;
      },
    });
    await expect(registry.run<{ value: number }, number>('demo.add', { value: 41 }, makeContext())).resolves.toBe(42);
  });

  it('refuses a duplicate id', () => {
    const registry = new CommandRegistry();
    registry.register({ id: 'demo', summary: 'one', async run() { return undefined; } });
    const code = errorCode(() => registry.register({ id: 'demo', summary: 'two', async run() { return undefined; } }));
    expect(code).toBe('duplicate_command');
  });

  it('refuses an unknown command', async () => {
    await expect(new CommandRegistry().run('missing', {}, makeContext())).rejects.toMatchObject({ code: 'unknown_command' });
  });

  it('refuses a missing capability before the command runs', async () => {
    const registry = new CommandRegistry();
    let ran = false;
    registry.register({
      id: 'demo.write',
      summary: 'write',
      requires: ['files:write'],
      async run() {
        ran = true;
        return undefined;
      },
    });
    await expect(registry.run('demo.write', {}, makeContext())).rejects.toMatchObject({ code: 'missing_capability' });
    expect(ran).toBe(false);
  });

  it('lists only what the context may run', () => {
    const registry = new CommandRegistry();
    registry.register({ id: 'demo.read', summary: 'read', requires: ['files:read'], async run() { return undefined; } });
    registry.register({ id: 'demo.write', summary: 'write', requires: ['files:write'], async run() { return undefined; } });
    expect(registry.list(makeContext(['files:read'])).map((command) => command.id)).toEqual(['demo.read']);
    expect(registry.list()).toHaveLength(2);
  });

  it('lets a command emit an event', async () => {
    const registry = new CommandRegistry();
    const ctx = makeContext();
    const seen: string[] = [];
    ctx.events.on('export.finished', (payload) => seen.push(payload.path));
    registry.register({
      id: 'demo.emit',
      summary: 'emit',
      async run(context) {
        context.events.emit('export.finished', { path: '/tmp/a.tif', bytes: 3 });
        return undefined;
      },
    });
    await registry.run('demo.emit', {}, ctx);
    expect(seen).toEqual(['/tmp/a.tif']);
  });
});

describe('EventBus', () => {
  it('delivers to every subscriber and stops after unsubscribe', () => {
    const bus = createEventBus();
    const seen: number[] = [];
    const off = bus.on('selection.changed', (payload) => seen.push(payload.count));
    bus.on('selection.changed', (payload) => seen.push(payload.count * 10));
    bus.emit('selection.changed', { path: '/a', count: 2 });
    off();
    bus.emit('selection.changed', { path: '/a', count: 3 });
    expect(seen).toEqual([2, 20, 30]);
  });

  it('keeps one listener throwing away from the others', () => {
    const bus = createEventBus();
    const seen: string[] = [];
    bus.on('document.closed', () => { throw new Error('boom'); });
    bus.on('document.closed', (payload) => seen.push(payload.path));
    bus.emit('document.closed', { path: '/a.nef' });
    expect(seen).toEqual(['/a.nef']);
    expect(bus.failuresFor('document.closed')).toHaveLength(1);
  });
});