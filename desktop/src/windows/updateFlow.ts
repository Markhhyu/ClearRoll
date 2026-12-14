import { create } from 'zustand';
import { platform } from '../platform';
import type { StringKey } from '../i18n';

interface Transfer {
  phase: 'idle' | 'downloading' | 'ready' | 'failed' | 'installing';
  version: string;
  percent: number;
  prompt: boolean;
  error: StringKey | null;
}
export const useUpdate = create<Transfer>(() => ({
  phase: 'idle', version: '', percent: 0, prompt: false, error: null,
}));

export function downloadFailure(error: unknown) {
  const key = error === 'integrity' || error === 'release' ? 'startupUpdate.integrity'
    : error === 'storage' ? 'startupUpdate.storage' : 'startupUpdate.failed';
  useUpdate.setState({ phase: 'failed', error: key, prompt: true });
}

export async function downloadUpdate(version: string) {
  const { phase } = useUpdate.getState();
  if (phase === 'installing' || phase === 'downloading') return;
  useUpdate.setState({ phase: 'downloading', version, percent: 0, error: null, prompt: false });
  try {
    const saved = await platform().downloadUpdate(version, false, percent => {
      if (useUpdate.getState().phase === 'downloading') useUpdate.setState({ percent });
    });
    if (!saved) throw new Error('missing installer');
    useUpdate.setState({ phase: 'ready', percent: 100, prompt: true });
  } catch (error) {
    downloadFailure(error);
  }
}
