import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useRef, useState } from 'react';
import { t } from '../i18n';
import { platform } from '../platform';
import { settingsStore } from '../state/settings';
import { checkWindowsUpdate } from './updateCheck';

interface Offer { current: string; version: string; url: string }

export function StartupUpdateDialog({ blocked }: { blocked: boolean }) {
  const [offer, setOffer] = useState<Offer | null>(null);
  const [failed, setFailed] = useState(false);
  const later = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const desktop = platform();
    if (desktop.kind !== 'tauri' || !settingsStore.getState().checkUpdatesOnStartup) return;
    let cancelled = false;
    async function check() {
      const { os, version } = await desktop.appPaths();
      // A StrictMode cleanup or an opt-out can happen before app info arrives.
      if (cancelled || os !== 'windows' || !version) return;
      const result = await checkWindowsUpdate(version, fetch, 'stable');
      if (cancelled || result.kind !== 'available' || result.version === settingsStore.getState().skippedUpdateVersion) return;
      setOffer({ current: version, version: result.version, url: result.url });
    }
    const unsubscribe = settingsStore.subscribe((state, previous) => {
      if (previous.checkUpdatesOnStartup && !state.checkUpdatesOnStartup) {
        cancelled = true;
        setOffer(null);
      }
    });
    // A failed startup check is silent. Settings retains the manual diagnostics.
    queueMicrotask(() => {
      if (!cancelled) void check().catch(() => {});
    });
    return () => { cancelled = true; unsubscribe(); };
  }, []);

  if (!offer || blocked) return null;
  const dismiss = () => setOffer(null);
  const skip = () => {
    settingsStore.getState().set('skippedUpdateVersion', offer.version);
    dismiss();
  };
  const download = async () => {
    try {
      await platform().openUrl(offer.url);
      dismiss();
    } catch {
      setFailed(true);
    }
  };
  return (
    <Dialog.Root open onOpenChange={open => { if (!open) dismiss(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content className="dialog update-prompt" data-testid="startup-update"
          onKeyDown={event => event.stopPropagation()}
          onOpenAutoFocus={event => { event.preventDefault(); later.current?.focus(); }}>
          <Dialog.Title asChild>
            <h2>{t('startupUpdate.title', { version: offer.version })}</h2>
          </Dialog.Title>
          <Dialog.Description className="dialog-body">
            {t('startupUpdate.description', { version: offer.current })}
          </Dialog.Description>
          {failed && <div className="dialog-body" role="alert">{t('startupUpdate.failed')}</div>}
          <div className="dialog-actions">
            <button className="btn skip-version" onClick={skip}>{t('startupUpdate.skip')}</button>
            <button className="btn" ref={later} onClick={dismiss}>{t('startupUpdate.later')}</button>
            <button className="btn primary" onClick={() => void download()}>{t('startupUpdate.download')}</button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
