import { useEffect, useRef, useState } from 'react';
import type { AiRuntimeStatus } from '@shared/protocol';
import { hostPort } from '../ports/host';
import { platform } from '../platform';
import { settingsStore, useSettings } from '../state/settings';
import { t } from '../i18n';
import { ToggleRow } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { clearDisplayCache, configureDisplayCache, displayCacheStatus, setDisplayCacheDirectory, type DisplayCacheStatus } from '../state/displayCache';
import { checkWindowsUpdate, type UpdateStatus } from './updateCheck';
import { downloadUpdate, useUpdate } from './updateFlow';

const GiB = 1024 ** 3;
export function formatBytes(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '—';
  return value >= GiB ? `${(value / GiB).toFixed(2)} GiB` : `${(value / 1024 ** 2).toFixed(1)} MiB`;
}
type MemoryReport = { total_bytes?: number; suspended_bytes?: number; pool?: { free_bytes?: number; live_bytes?: number; frame_high_water_bytes?: number };
  persistent?: { bytes?: number; source_bytes?: number; cached_negative_bytes?: number; cached_view_bytes?: number };
  pressure?: { idle_trim_seconds?: number; idle_trims?: number } };

export function MemorySettings() {
  const [memory, setMemory] = useState<MemoryReport | null>(null);
  const [aiStatus, setAiStatus] = useState<AiRuntimeStatus | null>(null);
  const [cache, setCache] = useState<DisplayCacheStatus | null>(null);
  const [cacheLoading, setCacheLoading] = useState(true);
  const [limit, setLimit] = useState('16');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const cacheRevision = useRef(0);
  // One sample at a time; unmount cancels the timer, not an engine job. A
  // queued report cannot pile up while the worker is busy developing a RAW.
  useEffect(() => {
    let mounted = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = async () => {
      const revision = cacheRevision.current;
      const client = hostPort();
      const aiPromise = Promise.resolve(
        typeof client.aiRuntimeStatus === 'function' ? client.aiRuntimeStatus() : null,
      ).catch(() => null);
      const results = await Promise.allSettled([client.memoryReport(), displayCacheStatus(), aiPromise]);
      if (!mounted) return;
      setCacheLoading(false);
      if (results[0].status === 'fulfilled') setMemory(results[0].value);
      if (revision === cacheRevision.current && results[1].status === 'fulfilled') {
        const value = results[1].value;
        setCache(value);
        if (!timer && value) setLimit(String(value.cap_bytes / GiB));
      }
      if (results[2].status === 'fulfilled' && results[2].value) {
        setAiStatus(results[2].value);
      }
      const failed = results.find((r, index) => (index === 0 || (index === 1 && revision === cacheRevision.current)) && r.status === 'rejected');
      if (failed?.status === 'rejected') setError(String(failed.reason));
      timer = setTimeout(() => void refresh(), 2000);
    };
    void refresh();
    return () => { mounted = false; clearTimeout(timer); };
  }, []);
  const releaseAiVram = async () => {
    const client = hostPort();
    if (typeof client.aiUnload !== 'function') return;
    setBusy(true); setError('');
    try {
      const res = await client.aiUnload();
      if (res?.ai) setAiStatus(res.ai);
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };
  const updateCache = async (action: () => Promise<void>) => {
    setBusy(true); setError('');
    try {
      await action();
      const current = await displayCacheStatus();
      cacheRevision.current++;
      setCache(current);
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };
  const applyLimit = () => {
    const n = Number(limit);
    if (!Number.isFinite(n) || n < 0 || n > 64) {
      setError(t('settingsPages.chooseACacheLimitBetween0And')); return;
    }
    void updateCache(() => configureDisplayCache(Math.round(n * GiB)));
  };
  const chooseDirectory = () => updateCache(async () => {
    const folder = await platform().pickFolder(t('settingsPages.chooseDisplayCacheFolder'));
    if (folder !== null) await setDisplayCacheDirectory(folder);
  });
  return <>
    <div className="settings-group">
      <div className="settings-heading">
        <h3>{t('settingsPages.engineAllocations')}</h3>
        <HelpTip
          text={t('settingsPages.thisLedgerCountsEngineAllocationsNotWhole')}
        />
      </div>
      <dl className="caption" data-testid="memory-ledger">
        <dt>{t('settingsPages.gpuBuffersTrackedByTheEngine')}</dt><dd>{formatBytes(memory?.total_bytes)}</dd>
        <dt>{t('settingsPages.decodedSources')}</dt><dd>{formatBytes(memory?.persistent?.source_bytes)}</dd>
        <dt>{t('settingsPages.negativeCache')}</dt><dd>{formatBytes(memory?.persistent?.cached_negative_bytes)}</dd>
        <dt>{t('settingsPages.printCache')}</dt><dd>{formatBytes(memory?.persistent?.cached_view_bytes)}</dd>
        <dt>{t('settingsPages.reusablePool')}</dt><dd>{formatBytes(memory?.pool?.free_bytes)}</dd>
        <dt>{t('settingsPages.suspendedFramesOnDisk')}</dt><dd>{formatBytes(memory?.suspended_bytes)}</dd>
      </dl>
    </div>
    {aiStatus && (
      <div className="settings-group" data-testid="ai-memory-group">
        <div className="settings-heading">
          <h3>{t('settingsPages.localAiRuntimeVram')}</h3>
          <HelpTip
            text={t('settingsPages.showsLoadedOnnxRuntimeSessionsAndAny')}
          />
        </div>
        <dl className="caption" data-testid="ai-memory-ledger">
          <dt>{t('dialogs.executionBackend')}</dt>
          <dd>{aiStatus.ep_preference} ({aiStatus.available_providers?.join(', ') || t('settingsPages.unprobed')})</dd>
          <dt>{t('settingsPages.smartRemovalWorker')}</dt>
          <dd>{aiStatus.smart_worker.running ? t('settingsPages.residentInMemory') : t('settingsPages.idleStopped')}</dd>
          {Object.entries(aiStatus.tasks ?? {}).map(([task, info]) => (
            <div key={task} style={{ display: 'contents' }}>
              <dt>{task}</dt>
              <dd>{info.loaded ? `${t('settingsPages.loaded')} (${info.provider || info.backend})` : info.configured ? t('settingsPages.standby') : t('settingsPages.notConfigured')}</dd>
            </div>
          ))}
        </dl>
        <div className="row" style={{ gap: 8, marginTop: 8 }}>
          <button
            type="button"
            className="btn"
            data-testid="ai-unload-now"
            disabled={busy}
            onClick={() => { void releaseAiVram(); }}
          >
            {t('settingsPages.releaseAiVram')}
          </button>
        </div>
      </div>
    )}
    <div className="settings-group">
      <div className="settings-heading">
        <h3>{t('settingsPages.displayCacheOnDisk')}</h3>
        <HelpTip
          text={t('settingsPages.recentPreviewsAlsoUseUpTo128')}
        />
      </div>
      {cache ? <>
        {cache.error
          ? <p className="caption" role="status">{t('settingsPages.cacheFolderUnavailableChooseAnotherFolderOr')} {cache.error}</p>
          : <p className="caption">{formatBytes(cache.bytes)} / {formatBytes(cache.cap_bytes)} · {cache.entries} {t('settingsPages.pictures')}</p>}
        <label>{t('settingsPages.limitGib0DisablesDiskCaching')}
          <input aria-label={t('settingsPages.cacheLimit')} type="number" min="0" max="64" step="1" value={limit} onChange={(e) => setLimit(e.target.value)} disabled={busy} style={{ width: 80, marginLeft: 8 }} />
        </label>
        <div className="row" style={{ gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
          <button className="btn" disabled={busy || !!cache.error} onClick={applyLimit}>{t('settingsPages.applyLimit')}</button>
          <button className="btn" disabled={busy || !!cache.error} onClick={() => void updateCache(clearDisplayCache)}>{t('settingsPages.clearDisplayCache')}</button>
          <button className="btn" disabled={busy || !!cache.error} onClick={() => void platform().reveal(cache.path).catch((e) => setError(String(e)))}>{t('settingsPages.showFolder')}</button>
          <button className="btn" disabled={busy} onClick={() => void chooseDirectory()}>{t('settingsPages.chooseFolder')}</button>
          {cache.custom && <button className="btn" disabled={busy} onClick={() => void updateCache(() => setDisplayCacheDirectory(null))}>{t('settingsPages.restoreDefaultFolder')}</button>}
        </div>
        <p className="caption mono" style={{ overflowWrap: 'anywhere' }}>{cache.path}</p>
      </> : <p className="caption">{platform().kind !== 'tauri'
        ? t('diagnosticSettings.availableInTheDesktopApplication')
        : cacheLoading ? t('settingsPages.loadingDisplayCache')
          : t('settingsPages.displayCacheIsUnavailable')}</p>}
    </div>
    {error && <p className="caption" role="alert">{error}</p>}
  </>;
}

function downloadable(status: UpdateStatus) {
  return status.kind === 'available' && !status.version.includes('-')
    && status.asset === `ClearRoll-${status.version}-x64-setup.exe`;
}

export function UpdateSettings({ version, os, onTransfer }: { version?: string; os?: string; onTransfer?: () => void }) {
  const transfer = useUpdate();
  const busy = transfer.phase === 'downloading' || transfer.phase === 'installing';
  const start = (target: string) => {
    onTransfer?.();
    void downloadUpdate(target);
  };
  const autoCheck = useSettings(s => s.checkUpdatesOnStartup);
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const check = async () => {
    setChecking(true);
    const result = await checkWindowsUpdate(version ?? '');
    if (result.kind === 'available' && downloadable(result) && useUpdate.getState().phase === 'idle') {
      const cached = await platform().downloadUpdate(result.version, true, () => {}).catch(() => false);
      if (cached && useUpdate.getState().phase === 'idle') {
        useUpdate.setState({ phase: 'ready', version: result.version, prompt: false });
      }
    }
    setStatus(result);
    setChecking(false);
  };
  return <div className="settings-group">
    <div className="settings-heading">
      <h3>{t('settingsPages.windowsUpdates')}</h3>
      <HelpTip text={t('settingsPages.updatePrivacy')} />
    </div>
    {os === 'windows' && <ToggleRow label={t('settingsPages.checkOnStartup')} on={autoCheck}
      onChange={on => settingsStore.getState().set('checkUpdatesOnStartup', on)} />}
    {transfer.phase === 'ready' && <button className="btn primary" onClick={() => {
      onTransfer?.();
      useUpdate.setState({ prompt: true });
    }}>{t('startupUpdate.resume', { version: transfer.version })}</button>}
    {transfer.phase === 'failed' && <button className="btn" onClick={() => start(transfer.version)}>{t('startupUpdate.retry')}</button>}
    <button className="btn" disabled={busy || checking || !version || (!!os && !/windows/i.test(os))} onClick={() => void check()}>
      {checking ? t('settingsPages.checking') : !version ? t('settingsPages.loadingAppVersion') : t('settingsPages.checkForWindowsUpdates')}
    </button>
    {status && <div className="caption" role="status">
      {status.kind === 'available' || status.kind === 'current' ? <>
        {status.kind === 'available' ? t('settingsPages.windowsUpdateAvailable') : t('settingsPages.noNewerMatchingWindowsRelease')}: {status.version}<br />{status.asset}
        <div>
          {downloadable(status) && status.version !== transfer.version &&
            <button className="btn primary" disabled={busy} onClick={() => start(status.version)}>{t('startupUpdate.download')}</button>}
          <button className="btn" onClick={() => void platform().openUrl(status.url)}>{t('settingsPages.openReleasePage')}</button></div>
      </> : status.kind === 'unavailable' ? t('settingsPages.noWindowsX64PackageWasFoundIn') : `${t('settingsPages.checkFailed')}: ${'reason' in status ? status.reason : ''}`}
    </div>}
  </div>;
}

export interface AgentAccess { enabled: boolean; runtime_available: boolean; executable: string; command: string; mcp_config: unknown }
export function AgentsSettings() {
  const [access, setAccess] = useState<AgentAccess | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  useEffect(() => {
    let alive = true;
    if (platform().kind === 'tauri') void platform().agentAccessGet().then((v) => {
      const access = v as AgentAccess;
      if (alive) setAccess(access);
    }).catch((e) => { if (alive) setError(String(e)); });
    return () => { alive = false; };
  }, []);
  const action = async (fn: () => Promise<void>) => { setBusy(true); setError(''); setNotice(''); try { await fn(); } catch (e) { setError(String(e)); } finally { setBusy(false); } };
  return <div className="settings-group">
    <div className="settings-heading">
      <h3>{t('settingsPages.commandLineAndAgents')}</h3>
      <HelpTip
        text={t('settingsPages.offByDefaultWhenEnabledLocalTools')}
      />
    </div>
    <ToggleRow label={t('settingsPages.allowLocalCommandLineAndAgentAccess')} on={access?.enabled ?? false} disabled={!access || busy}
      onChange={(enabled) => void action(async () => setAccess(await platform().agentAccessSet(enabled) as AgentAccess))} />
    {!access ? <p className="caption">{platform().kind !== 'tauri'
      ? t('diagnosticSettings.availableInTheDesktopApplication')
      : error ? t('settingsPages.couldNotLoadLocalToolSettings')
        : t('settingsPages.loadingLocalToolSettings')}</p> : <>
      {!access.runtime_available && <p className="caption" role="status">{t('settingsPages.thisBuildDoesNotIncludeTheAgent')}</p>}
      <div className="row" style={{ gap: 8 }}>
        <button className="btn" disabled={busy || !access.runtime_available} onClick={() => void action(async () => { const p = await platform().agentCliInstall(); setNotice(`${t('settingsPages.commandInstalled')}: ${p}`); })}>{t('settingsPages.installCommand')}</button>
        <button className="btn" disabled={busy} onClick={() => void action(async () => { await platform().agentCliUninstall(); setNotice(t('settingsPages.managedCommandRemoved')); })}>{t('settingsPages.removeCommand')}</button>
      </div>
      <p className="caption mono" style={{ overflowWrap: 'anywhere' }}>{access.executable}</p>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 'calc(12px * var(--ui-scale))', marginTop: 'calc(12px * var(--ui-scale))' }}>
        <details style={{ width: '100%', minWidth: 0 }}>
          <summary style={{ cursor: 'pointer', lineHeight: 1.5, paddingBlock: 'calc(4px * var(--ui-scale))' }}>{t('settingsPages.mcpConfiguration')}</summary>
          <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', lineHeight: 1.5, margin: 'calc(8px * var(--ui-scale)) 0 0' }}>{JSON.stringify(access.mcp_config, null, 2)}</pre>
        </details>
        <button className="btn" style={{ height: 'auto', maxWidth: '100%', lineHeight: 1.4, padding: 'calc(6px * var(--ui-scale)) calc(14px * var(--ui-scale))' }} disabled={busy || !access.runtime_available}
          onClick={() => void action(async () => { await navigator.clipboard.writeText(JSON.stringify(access.mcp_config, null, 2)); setNotice(t('settingsPages.configurationCopied')); })}>{t('settingsPages.copyMcpConfiguration')}</button>
      </div>
    </>}
    {notice && <p className="caption" role="status">{notice}</p>}
    {error && <p className="caption" role="alert">{error}</p>}
  </div>;
}
