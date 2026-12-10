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
import { tz } from '../i18n';
import { InstalledPackCard, RepositoryPackCard } from './PackCards';

type ActiveInstall = {
  operationId: string;
  progress?: PackInstallProgress;
  cancel?: 'requested' | 'too_late';
};

function installStage(progress?: PackInstallProgress) {
  switch (progress?.stage) {
    case 'reading': return tz('Reading ZIP…', '正在读取 ZIP…');
    case 'fetching_index': return tz('Checking the signed index…', '正在核验签名索引…');
    case 'downloading': return tz('Downloading the pack…', '正在下载内容包…');
    case 'verifying': return tz('Verifying files…', '正在校验文件…');
    case 'staging': return tz('Preparing files…', '正在准备安装文件…');
    case 'committing': return tz('Finishing installation…', '正在完成安装…');
    default: return tz('Starting installation…', '正在开始安装…');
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
        setNotice(tz('Installation cancelled. Installed versions were not changed.', '安装已取消，已安装版本未变更。'));
      } else {
        setError(tz(`Installation did not finish. Check the installed versions before retrying. ${message}`,
          `安装未完成，请查看已安装版本后再重试。 ${message}`));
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
      setError(tz(`Could not request cancellation: ${String(e)}`, `无法请求取消：${String(e)}`));
    }
  };

  const install = () => void action(async () => {
    const path = await platform().pickPackArchive(tz('Install content pack', '安装内容包'));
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
      <div className="pack-actions" role="group" aria-label={tz('Get content packs', '获取内容包')}>
        <button className="btn" type="button" disabled={busy} onClick={checkRepository}>{tz('Check signed repository', '查看可用内容包')}</button>
        <button className="btn" type="button" disabled={busy} onClick={install}>{tz('Install or update from ZIP…', '从 ZIP 安装…')}</button>
      </div>
      {notice && <p className="pack-message" role="status">{notice}</p>}
      {busy && !installing && <p className="pack-message" role="status">{tz('Working…', '正在处理…')}</p>}
      {installing && (
        <div className="pack-progress">
          <span role="status">
            {installing.cancel === 'requested' && installing.progress?.cancellable ? tz('Cancelling installation…', '正在取消安装…')
              : installing.cancel === 'too_late' ? tz('Finishing; the installation result is pending.', '安装正在收尾，正在等待结果。')
                : installStage(installing.progress)}
          </span>
          <progress aria-label={tz('Pack installation progress', '内容包安装进度')}
            max={installing.progress?.total || undefined}
            value={installing.progress?.total ? installing.progress.completed : undefined} />
          {packPort().cancelInstall && (
            <button className="btn" type="button" disabled={!installing.progress?.cancellable || !!installing.cancel}
              onClick={() => void cancelInstall()}>{tz('Cancel installation', '取消安装')}</button>
          )}
        </div>
      )}
      {error && <p className="pack-message" role="alert">{error}</p>}
      {repository && (!repository.configured ? (
        <p className="pack-message" role="status">{tz('This build has no trusted pack repository configured.', '此构建尚未配置可信内容包仓库。')}</p>
      ) : repository.packs.length === 0 ? (
        <p className="pack-message" role="status">{tz('No compatible new versions in the signed index.', '暂时没有可安装的新包或更新。')}</p>
      ) : (
        <section className="pack-section" aria-labelledby="pack-available-heading">
          <h3 id="pack-available-heading">{tz('Available downloads', '可用下载')}</h3>
          <div className="pack-list">
            {repository.packs.map((item) => (
              <RepositoryPackCard key={`${item.id}@${item.version}`} pack={item} busy={busy} size={formatPackSize(item.size)}
                onInstall={() => installFromRepository(item)}
                onIgnore={packs?.some((pack) => pack.id === item.id) ? () => ignore(item.id, item.version, true) : undefined} />
            ))}
          </div>
        </section>
      ))}
      <section className="pack-section" aria-labelledby="pack-installed-heading">
        <h3 id="pack-installed-heading">{tz('Installed', '已安装')}</h3>
        {packs === null ? (
          <p className="pack-message" role="status">{tz('Loading packs…', '正在读取内容包…')}</p>
        ) : packs.length === 0 ? (
          <p className="pack-empty">{tz('No packs installed. Find a pack above or install one from a ZIP archive.', '尚未安装内容包。可查看可下载的包，或从 ZIP 安装。')}</p>
        ) : (
          <div className="pack-list">
            {packs.map((pack) => (
              <InstalledPackCard key={pack.id} pack={pack} busy={busy}
                onActivate={(version) => setActive(pack.id, version)}
                onRemove={(version) => prepareRemoval(pack.id, version)}
                onUnignore={(version) => ignore(pack.id, version, false)}
                confirmation={confirmRemove?.id === pack.id && (
                  <div className="pack-confirmation" role="group" aria-label={tz('Confirm uninstall', '确认卸载')}>
                    <p>{confirmRemove.version === undefined
                      ? tz('Uninstall removes all versions. Photos that need this pack may require it to be reinstalled or re-linked. Disable keeps the files.', '卸载会移除此包的所有版本。引用它的照片可能需要重新安装或重新链接。禁用会保留文件。')
                      : tz(`Only version ${confirmRemove.version} will be removed. Other versions stay installed. No replacement will be selected automatically. Photos pinned to this version may need Re-link.`,
                        `仅移除 ${confirmRemove.version} 版本，其他版本保留。引用此版本的照片可能需要重新链接，替代版本需手动选择。`)}</p>
                    {confirmRemove.blocked.length > 0 && (
                      <p>{tz('These active packs will be blocked:', '下列已启用的包将因缺少依赖而停用：')}{' '}
                        {confirmRemove.blocked.map((id) => packs.find((entry) => entry.id === id)?.name ?? id).join(', ')}</p>
                    )}
                    <div className="pack-actions">
                      <button className="btn" type="button" disabled={busy} onClick={() => setConfirmRemove(null)}>{tz('Cancel', '取消')}</button>
                      <button className="btn" type="button" disabled={busy} onClick={() => remove(confirmRemove)}>{confirmRemove.version === undefined
                        ? tz('Uninstall all versions', '卸载全部版本') : tz(`Remove ${confirmRemove.version}`, `移除 ${confirmRemove.version}`)}</button>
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
