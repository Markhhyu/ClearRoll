// A workspace lease can reject both autosave and rendering, in either
// order. Keep at most one failure per operation for the current editor.
type Operation = 'save' | 'live' | 'full';
type Message = { lastError: string; status: string };
type Current = { lastError: string | null; status: string };

export function createEditorFailures() {
  const pending = new Map<Operation, Message>();
  let prior: string | null = null;
  function reset() {
    pending.clear();
    prior = null;
  }
  return {
    reset,
    has: (kind: Operation) => pending.has(kind),
    record(kind: Operation, state: Current, message: Message) {
      if (![...pending.values()].some(issue => issue.lastError === state.lastError)) prior = state.lastError;
      pending.delete(kind);
      pending.set(kind, message);
    },
    recover(kind: Operation, state: Current): Partial<Current> | undefined {
      if (!pending.size) return;
      let ownsError = false, ownsStatus = false;
      for (const [op, issue] of pending) {
        if (op !== kind && !(kind === 'full' && op === 'live')) continue;
        ownsError ||= state.lastError === issue.lastError;
        ownsStatus ||= state.status === issue.status;
        pending.delete(op);
      }
      const remaining = [...pending.values()].at(-1);
      const lastError = remaining?.lastError ?? prior;
      if (!remaining) prior = null;
      if (!ownsError && !ownsStatus) return;
      return {
        ...(ownsError && { lastError }),
        ...(ownsStatus && { status: remaining?.status ?? '' }),
      };
    },
  };
}
