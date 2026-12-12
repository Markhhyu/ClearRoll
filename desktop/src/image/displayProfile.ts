import type { DisplayProfile } from '../platform';

const SETTLE_MS = 120;

/** Coalesce window notifications and reject a reply from a previous display. */
export function watchDisplayProfile(read: () => Promise<DisplayProfile>, changed: (value: DisplayProfile | null) => void) {
  let current: string | undefined;
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const refresh = () => {
    const latest = ++generation;
    clearTimeout(timer);
    const sample = (canRetry: boolean) => {
      void read().then((value) => {
        const { monitor, profile } = value;
        if (latest !== generation) return;
        // Windows can lose the target during a move even after its native
        // retry. There may be no more events once the window comes to rest.
        if (canRetry && monitor === null && profile.status === 'missing') {
          timer = setTimeout(() => sample(false), SETTLE_MS);
          return;
        }
        const fingerprint = profile.status === 'icc' ? profile.sha256 : profile.status;
        const key = `${monitor ?? ''}|${fingerprint}`;
        if (current === key) return;
        current = key;
        changed(value);
      }).catch(() => {
        if (latest !== generation || current === undefined) return;
        current = undefined;
        changed(null);
      });
    };
    timer = setTimeout(() => sample(true), SETTLE_MS);
  };

  return {
    refresh,
    stop() {
      generation++;
      clearTimeout(timer);
    },
  };
}

// A WCS lookup can finish before React presents the new canvas. Keep only
// the last drawn identity for the opt-in live bridge, outside diagnostics.
let drawn: DisplayProfile | null = null;
let sequence = 0;

export function recordDisplayDraw(value: DisplayProfile | null) {
  if (value === drawn) return;
  drawn = value;
  sequence++;
}

export function displayDrawSnapshot() {
  return { sequence, display: structuredClone(drawn) };
}
