// commands.ts - the command layer: one door between the UI, scripts and
// future plugin packs, and the application's ports.
//
// A command is data: an id, a summary, optional capability
// requirements, an undo policy and a `run` that sees `CommandContext` - ports
// only, never the store, React or Tauri.
//
// Two rules keep it usable as a public surface:
//   1. args and results must be JSON-safe (no functions, no class instances).
//   2. a command decides through a port; it never reaches into `state/`.

import { hostPort, type HostPort } from '../ports/host';
import { createEventBus, type EventBus } from './events';

export type Capability =
  | 'host:read'
  | 'host:render'
  | 'host:export'
  | 'host:control'
  | 'files:read'
  | 'files:write'
  | 'catalog:read'
  | 'catalog:write'
  | 'settings:read'
  | 'settings:write';

export interface CommandContext {
  readonly host: HostPort;
  readonly events: EventBus;
  readonly capabilities: ReadonlySet<Capability>;
}

export type UndoPolicy = 'snapshot' | 'inverse' | 'none';

export interface Command<P = unknown, R = unknown> {
  readonly id: string;
  readonly summary: string;
  readonly requires?: readonly Capability[];
  /** `snapshot` = the existing undo stack; `inverse` = run() returns its undo. */
  readonly undo?: UndoPolicy;
  run(ctx: CommandContext, args: P): Promise<R>;
}

export interface CommandMeta {
  readonly id: string;
  readonly summary: string;
  readonly requires: readonly Capability[];
  readonly undo: UndoPolicy;
}

export type CommandErrorCode = 'duplicate_command' | 'unknown_command' | 'missing_capability';

export class CommandError extends Error {
  constructor(readonly code: CommandErrorCode, message: string) {
    super(message);
    this.name = 'CommandError';
  }
}

export class CommandRegistry {
  private readonly commands = new Map<string, Command<unknown, unknown>>();

  register<P, R>(command: Command<P, R>): void {
    if (this.commands.has(command.id)) {
      throw new CommandError('duplicate_command', `command '${command.id}' is already registered`);
    }
    this.commands.set(command.id, command as unknown as Command<unknown, unknown>);
  }

  has(id: string): boolean {
    return this.commands.has(id);
  }

  /** Commands the context is allowed to run, in registration order. */
  list(ctx?: Pick<CommandContext, 'capabilities'>): readonly CommandMeta[] {
    return [...this.commands.values()]
      .filter((command) => !ctx || (command.requires ?? []).every((cap) => ctx.capabilities.has(cap)))
      .map((command) => ({
        id: command.id,
        summary: command.summary,
        requires: command.requires ?? [],
        undo: command.undo ?? 'none',
      }));
  }

  async run<P, R = unknown>(id: string, args: P, ctx: CommandContext): Promise<R> {
    const command = this.commands.get(id);
    if (!command) throw new CommandError('unknown_command', `no command '${id}'`);
    for (const capability of command.requires ?? []) {
      if (!ctx.capabilities.has(capability)) {
        throw new CommandError('missing_capability', `command '${id}' requires '${capability}'`);
      }
    }
    return (await command.run(ctx, args)) as R;
  }
}

const desktopCommands = new CommandRegistry();
const desktopEvents = createEventBus();
const desktopCapabilities: ReadonlySet<Capability> = new Set(['host:control']);
const restartHostCommand: Command<void, void> = {
  id: 'host.restart',
  summary: 'Restart the rendering engine',
  requires: ['host:control'],
  run: (context) => context.host.restart(),
};
desktopCommands.register(restartHostCommand);

export function restartHost(): Promise<void> {
  return desktopCommands.run(restartHostCommand.id, undefined, {
    host: hostPort(), events: desktopEvents, capabilities: desktopCapabilities,
  });
}
