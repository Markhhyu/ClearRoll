import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useRef, useState } from 'react';
import { t, type StringKey } from '../i18n';
import { platform } from '../platform';
import { prepareWindowClose, sessionStore } from '../state/session';
import { settingsStore } from '../state/settings';
import { checkWindowsUpdate } from './updateCheck';
import { downloadFailure, downloadUpdate, useUpdate } from './updateFlow';

interface Offer { current: string; version: string }

async function install() {
  const { phase, version } = useUpdate.getState();
  if (phase !== 'ready') return;
  const retry = (error: StringKey) => useUpdate.setState({ phase: 'ready', error });
  useUpdate.setState({ phase: 'installing', error: null });
  if (sessionStore.getState().batchExporting) return retry('startupUpdate.busy');
  try {
    if (!await prepareWindowClose()) return retry('startupUpdate.save');
  } catch {
    // Save failures must not be reported as installer or download failures.
    // Keep the verified download available for an explicit retry.
    return retry('startupUpdate.save');
  }
  try {
    if (sessionStore.getState().batchExporting) return retry('startupUpdate.busy');
    await platform().installUpdate(version);
  } catch (error) {
    if (error === 'integrity') return downloadFailure(error);
    return retry('startupUpdate.launch');
  }
  // The normal close handler may still veto the request. Never relaunch the
  // wizard because a window could not close or an export started meanwhile.
  try {
    if (!sessionStore.getState().batchExporting) await platform().closeWindow();
  } catch (error) {
    platform().log('warn', 'Update window close failed: ' + String(error));
  } finally {
    useUpdate.setState(useUpdate.getInitialState(), true);
  }
}

export function StartupUpdateDialog({ blocked }: { blocked: boolean }) {
  const [offer, setOffer] = useState<Offer | null>(null);
  const later = useRef<HTMLButtonElement>(null);
  const transfer = useUpdate();

  useEffect(() => {
    const desktop = platform();
    if (desktop.kind !== 'tauri' || !settingsStore.getState().checkUpdatesOnStartup) return;
    let cancelled = false;
    async function check() {
      const { os, version } = await desktop.appPaths();
      if (cancelled || os !== 'windows' || !version) return;
      const result = await checkWindowsUpdate(version, fetch, 'stable');
      if (cancelled || result.kind !== 'available' || result.version === settingsStore.getState().skippedUpdateVersion) return;
      // Reuse a prior download only after native verification. This probe never downloads an installer.
      const cached = await desktop.downloadUpdate(result.version, true, () => {}).catch(() => false);
      if (cancelled || useUpdate.getState().phase !== 'idle') return;
      if (cached) useUpdate.setState({ phase: 'ready', version: result.version, prompt: true });
      else setOffer({ current: version, version: result.version });
    }
    const unsubscribe = settingsStore.subscribe((state, previous) => {
      if (previous.checkUpdatesOnStartup && !state.checkUpdatesOnStartup) {
        cancelled = true;
        setOffer(null);
      }
    });
    queueMicrotask(() => { if (!cancelled) void check().catch(() => {}); });
    return () => { cancelled = true; unsubscribe(); };
  }, []);

  const { phase, percent, error } = transfer;
  if (phase === 'downloading') return (
    <div className="update-progress" role="status">
      {t('startupUpdate.progress', { version: transfer.version, percent })}
      <progress max={100} value={percent} />
    </div>
  );
  if (blocked || (phase === 'idle' ? !offer : !transfer.prompt)) return null;
  const version = phase === 'idle' ? offer!.version : transfer.version;
  const installing = phase === 'installing';
  const ready = phase === 'ready' || installing;
  const dismiss = () => {
    if (installing) return;
    setOffer(null);
    useUpdate.setState({ prompt: false, error: null });
  };
  const skip = () => {
    settingsStore.getState().set('skippedUpdateVersion', version);
    dismiss();
  };
  const submit = () => {
    setOffer(null);
    if (ready) void install();
    else void downloadUpdate(version);
  };
  const title = ready ? 'startupUpdate.complete' : phase === 'failed' ? 'startupUpdate.interrupted' : 'startupUpdate.title';
  const action = installing ? 'startupUpdate.starting' : ready ? 'startupUpdate.install'
    : phase === 'failed' ? 'startupUpdate.retry' : 'startupUpdate.download';
  return (
    <Dialog.Root key={title} open onOpenChange={open => { if (!open) dismiss(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content className="dialog update-prompt" data-testid="startup-update"
          onKeyDown={event => event.stopPropagation()}
          onOpenAutoFocus={event => { event.preventDefault(); later.current?.focus(); }}>
          <Dialog.Title asChild><h2>{t(title, { version })}</h2></Dialog.Title>
          <Dialog.Description className="dialog-body">
            {ready ? t('startupUpdate.confirm') : phase === 'failed' ? t('startupUpdate.notInstalled')
              : t('startupUpdate.description', { version: offer!.current })}
          </Dialog.Description>
          {error && <div className="dialog-body" role="alert">{t(error)}</div>}
          <div className="dialog-actions">
            {phase === 'idle' && <button className="btn skip-version" onClick={skip}>{t('startupUpdate.skip')}</button>}
            <button className="btn" ref={later} disabled={installing} onClick={dismiss}>
              {t(ready ? 'startupUpdate.defer' : 'startupUpdate.later')}
            </button>
            <button className="btn primary" disabled={installing} onClick={submit}>{t(action)}</button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
