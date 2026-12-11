import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useState } from 'react';
import { t } from '../i18n';
import { hostMessage } from '../i18n/hostMessages';
import { restartHost } from '../app/commands';
import { hostPort } from '../ports/host';
import { platform } from '../platform';
import { useSession } from '../state/session';

/** The engine failed to start or keeps dying: say so, in words, with the log tail. */
export function HostFailure() {
  const st = useSession((s) => s.hostState);
  const [detailOpen, setDetailOpen] = useState(false);
  const [tail, setTail] = useState<string>('');
  const failed = st.phase === 'failed';
  useEffect(() => {
    if (!failed) return;
    // The host's own stderr: where a driver says what it could not do.
    void hostPort()
      .diagnostics()
      .then((d) => setTail(((d as { stderr_tail?: string[] }).stderr_tail ?? []).join('\n')))
      .catch(() => {});
  }, [failed]);
  if (st.phase === 'restarting')
    return (
      <div className="host-banner" role="status">
        {t('hostFailureDialog.theEngineStoppedAndIsBeingRestarted')}
      </div>
    );
  if (st.phase !== 'failed') return null;
  const detail = tail || st.detail || '';
  const vulkan = /vulkan|\bvk|no .*device|GPU/i.test(st.reason + ' ' + detail);
  return (
    <Dialog.Root open>
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content className="dialog" data-testid="host-failure" aria-describedby={undefined}>
          <Dialog.Title asChild>
            <h2>{t('hostFailureDialog.theRenderEngineCouldNotStart')}</h2>
          </Dialog.Title>
          <div className="dialog-body">
            <p>{hostMessage(st.reason)}</p>
            {vulkan && (
              <p className="caption">
                {t('hostFailureDialog.clearrollRendersOnTheGpuThroughVulkan')}
              </p>
            )}
            {detail && (
              <details open={detailOpen} onToggle={(e) => setDetailOpen((e.target as HTMLDetailsElement).open)}>
                <summary>{t('hostFailureDialog.engineLog')}</summary>
                <div className="mono" style={{ maxHeight: 220, overflow: 'auto' }}>
                  {detail}
                </div>
              </details>
            )}
          </div>
          <div className="dialog-actions">
            <button className="btn" onClick={() => void platform().appPaths().then((p) => platform().reveal(p.logs))}>
              {t('dialogs.showLogs')}
            </button>
            <button className="btn primary" onClick={() => void restartHost()}>
              {t('dialogs.restartEngine')}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
