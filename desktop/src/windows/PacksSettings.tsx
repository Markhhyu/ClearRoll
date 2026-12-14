// PacksSettings.tsx — the installed L1 content packs and the install door.

import { useCallback, useEffect, useRef, useState } from 'react';
import { platform } from '../platform';
import {
  packPort, PACK_INSTALL_CANCELLED, type InstalledPack, type RepositoryPack,
  type PackInstallOptions, type PackInstallProgress, type PackInstallResult,
} from '../ports/packs';
import { bootPackBorders } from '../state/borders';
import { refreshPackPresets } from '../state/presets';
import { refreshPackCatalog } from '../state/session';
import { t } from '../i18n';
import { InstalledPackCard, isRecommendedSubjectModel, RepositoryPackCard } from './PackCards';

type ActiveInstall = {
  operationId: string;
  progress?: PackInstallProgress;
  cancel?: 'requested' | 'too_late';
};

function installStage(progress?: PackInstallProgress) {
  switch (progress?.stage) {
    case 'reading': return t('packsSettings.readingZip');
    case 'fetching_index': return t('packsSettings.checkingTheSignedIndex');
    case 'downloading': return t('packsSettings.downloadingThePack');
    case 'verifying': return t('packsSettings.verifyingFiles');
    case 'staging': return t('packsSettings.preparingFiles');
    case 'committing': return t('packsSettings.finishingInstallation');
    default: return t('packsSettings.startingInstallation');
  }
}

function formatPackSize(bytes?: number): string {
  if (!bytes || bytes <= 0) return '';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

export function PacksSettings({
  autoCheck = false,
  onAutoChecked,
}: { autoCheck?: boolean; onAutoChecked?: () => void } = {}) {
  const [packs, setPacks] = useState<InstalledPack[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [installing, setInstalling] = useState<ActiveInstall | null>(null);
  const activeOperation = useRef<string | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [confirmRemove, setConfirmRemove] = useState<{ id: string; version?: string; blocked: string[] } | null>(null);
  const [repository, setRepository] = useState<{ configured: boolean; packs: RepositoryPack[] } | null>(null);

  const refresh = async () => {
    try {
      setPacks((await packPort().list()).packs);
      setError('');
    } catch (e) {
      setPacks([]);
      setError(String(e));
    }
  };

  useEffect(() => { void refresh(); }, []);

  const action = async (fn: () => Promise<void>) => {
    setBusy(true); setError(''); setNotice('');
    try { await fn(); } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const reloadContent = async () => {
    await Promise.all([refresh(), refreshPackCatalog(), refreshPackPresets(), bootPackBorders()]);
  };

  const installPack = async (run: (options: PackInstallOptions) => Promise<PackInstallResult>) => {
    const operationId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');
    activeOperation.current = operationId;
    setInstalling({ operationId });
    try {
      return await run({
        operationId,
        onProgress: (progress) => setInstalling((current) => current?.operationId === operationId
          ? { ...current, progress } : current),
      });
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      if (message === PACK_INSTALL_CANCELLED) {
        setNotice(t('packsSettings.installationCancelledInstalledVersionsWereNotChanged'));
      } else {
        setError(t('packsSettings.installationDidNotFinishCheckTheInstalled', { message }));
      }
      return null;
    } finally {
      if (activeOperation.current === operationId) {
        activeOperation.current = null;
        setInstalling(null);
      }
    }
  };

  const cancelInstall = async () => {
    const port = packPort();
    if (!installing?.progress?.cancellable || installing.cancel || !port.cancelInstall) return;
    const { operationId } = installing;
    const update = (cancel?: ActiveInstall['cancel']) => setInstalling((current) => current?.operationId === operationId
      ? { ...current, cancel } : current);
    update('requested');
    try {
      const result = await port.cancelInstall(operationId);
      if (result !== 'accepted') update('too_late');
    } catch (e) {
      if (activeOperation.current !== operationId) return;
      update();
      setError(t('packsSettings.couldNotRequestCancellation', { value: String(e) }));
    }
  };

  const install = () => void action(async () => {
    const path = await platform().pickPackArchive(t('packsSettings.installContentPack'));
    if (!path) return;
    const result = await installPack((options) => packPort().install(path, options));
    if (!result) return;
    setError('');
    setNotice(`${result.name} ${result.version}`);
    await reloadContent();
  });

  const prepareRemoval = (id: string, version?: string) => void action(async () => {
    setConfirmRemove(null);
    const blocked = await packPort().uninstallImpact?.(id, version) ?? [];
    setConfirmRemove({ id, version, blocked });
  });

  const remove = ({ id, version }: NonNullable<typeof confirmRemove>) => void action(async () => {
    setConfirmRemove(null);
    try {
      if (version === undefined) await packPort().uninstall(id);
      else await packPort().uninstall(id, version);
    } finally {
      // The index can commit even if Windows refuses to delete a locked file.
      await reloadContent();
    }
  });

  const setActive = (id: string, version: string | null) => void action(async () => {
    await packPort().setActive(id, version);
    await reloadContent();
  });

  const ignore = (id: string, version: string, ignored: boolean) => void action(async () => {
    await packPort().setIgnored(id, version, ignored);
    await refresh();
    if (ignored) setRepository((current) => current
      ? { ...current, packs: current.packs.filter((item) => item.id !== id || item.version !== version) } : current);
  });

  const checkRepository = useCallback(() => {
    void (async () => {
      setBusy(true); setError(''); setNotice('');
      try {
        setRepository(null);
        setRepository(await packPort().repositoryList());
      } catch (e) {
        setError(String(e));
      } finally {
        setBusy(false);
      }
    })();
  }, []);

  useEffect(() => {
    if (!autoCheck) return;
    onAutoChecked?.();
    checkRepository();
  }, [autoCheck, checkRepository, onAutoChecked]);

  const installFromRepository = (item: RepositoryPack) => void action(async () => {
    const result = await installPack((options) => packPort().repositoryInstall(item.id, item.version, options));
    if (!result) return;
    setError('');
    setNotice(`${result.name} ${result.version}`);
    setRepository((current) => current
      ? { ...current, packs: current.packs.filter((entry) => entry.id !== item.id || entry.version !== item.version) } : current);
    await reloadContent();
  });

  return (
    <div className="pack-settings">
      <div className="pack-actions" role="group" aria-label={t('packsSettings.getContentPacks')}>
        <button className="btn" type="button" disabled={busy} onClick={checkRepository}>{t('packsSettings.checkSignedRepository')}</button>
        <button className="btn" type="button" disabled={busy} onClick={install}>{t('packsSettings.installOrUpdateFromZip')}</button>
      </div>
      {notice && <p className="pack-message" role="status">{notice}</p>}
      {busy && !installing && <p className="pack-message" role="status">{t('packsSettings.working')}</p>}
      {installing && (
        <div className="pack-progress">
          <span role="status">
            {installing.cancel === 'requested' && installing.progress?.cancellable ? t('packsSettings.cancellingInstallation')
              : installing.cancel === 'too_late' ? t('packsSettings.finishingTheInstallationResultIsPending')
                : installStage(installing.progress)}
          </span>
          <progress aria-label={t('packsSettings.packInstallationProgress')}
            max={installing.progress?.total || undefined}
            value={installing.progress?.total ? installing.progress.completed : undefined} />
          {packPort().cancelInstall && (
            <button className="btn" type="button" disabled={!installing.progress?.cancellable || !!installing.cancel}
              onClick={() => void cancelInstall()}>{t('packsSettings.cancelInstallation')}</button>
          )}
        </div>
      )}
      {error && <p className="pack-message" role="alert">{error}</p>}
      {repository && (!repository.configured ? (
        <p className="pack-message" role="status">{t('packsSettings.thisBuildHasNoTrustedPackRepository')}</p>
      ) : repository.packs.length === 0 ? (
        <p className="pack-message" role="status">{t('packsSettings.noCompatibleNewVersionsInTheSigned')}</p>
      ) : (
        <section className="pack-section" aria-labelledby="pack-available-heading">
          <h3 id="pack-available-heading">{t('packsSettings.availableDownloads')}</h3>
          <div className="pack-list">
            {[...repository.packs]
              .sort((a, b) => Number(isRecommendedSubjectModel(b)) - Number(isRecommendedSubjectModel(a)))
              .map((item) => (
              <RepositoryPackCard key={`${item.id}@${item.version}`} pack={item} busy={busy} size={formatPackSize(item.size)}
                onInstall={() => installFromRepository(item)}
                onIgnore={packs?.some((pack) => pack.id === item.id) ? () => ignore(item.id, item.version, true) : undefined} />
            ))}
          </div>
        </section>
      ))}
      <section className="pack-section" aria-labelledby="pack-installed-heading">
        <h3 id="pack-installed-heading">{t('setAgentsInstalled')}</h3>
        {packs === null ? (
          <p className="pack-message" role="status">{t('packsSettings.loadingPacks')}</p>
        ) : packs.length === 0 ? (
          <p className="pack-empty">{t('packsSettings.noPacksInstalledFindAPackAbove')}</p>
        ) : (
          <div className="pack-list">
            {packs.map((pack) => (
              <InstalledPackCard key={pack.id} pack={pack} busy={busy}
                onActivate={(version) => setActive(pack.id, version)}
                onRemove={(version) => prepareRemoval(pack.id, version)}
                onUnignore={(version) => ignore(pack.id, version, false)}
                confirmation={confirmRemove?.id === pack.id && (
                  <div className="pack-confirmation" role="group" aria-label={t('packsSettings.confirmUninstall')}>
                    <p>{confirmRemove.version === undefined
                      ? t('packsSettings.uninstallRemovesAllVersionsPhotosThatNeed')
                      : t('packsSettings.onlyVersionWillBeRemovedOtherVersions', { version: confirmRemove.version })}</p>
                    {confirmRemove.blocked.length > 0 && (
                      <p>{t('packsSettings.theseActivePacksWillBeBlocked')}{' '}
                        {confirmRemove.blocked.map((id) => packs.find((entry) => entry.id === id)?.name ?? id).join(', ')}</p>
                    )}
                    <div className="pack-actions">
                      <button className="btn" type="button" disabled={busy} onClick={() => setConfirmRemove(null)}>{t('canvas.cancel')}</button>
                      <button className="btn" type="button" disabled={busy} onClick={() => remove(confirmRemove)}>{confirmRemove.version === undefined
                        ? t('packsSettings.uninstallAllVersions') : t('packsSettings.remove', { version: confirmRemove.version })}</button>
                    </div>
                  </div>
                )}
              />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
