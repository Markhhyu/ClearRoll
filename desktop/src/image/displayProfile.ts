import type { DisplayProfile } from '../platform';

/** Coalesce window notifications and reject a reply from a previous display. */
export function watchDisplayProfile(read: () => Promise<DisplayProfile>, changed: () => void) {
  let current: string | undefined;
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const refresh = () => {
    const latest = ++generation;
    clearTimeout(timer);
    timer = setTimeout(() => {
      void read().then(({ monitor, profile }) => {
        if (latest !== generation) return;
        const fingerprint = profile.status === 'icc' ? profile.sha256 : profile.status;
        const key = `${monitor ?? ''}|${fingerprint}`;
        if (current === key) return;
        current = key;
        changed();
      }).catch(() => {
        if (latest !== generation || current === undefined) return;
        current = undefined;
        changed();
      });
    }, 120);
  };

  return {
    refresh,
    stop() {
      generation++;
      clearTimeout(timer);
    },
  };
}
