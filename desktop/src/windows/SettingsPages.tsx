import { useEffect, useRef, useState } from 'react';
import type { AiRuntimeStatus } from '@shared/protocol';
import { hostPort } from '../ports/host';
import { platform } from '../platform';
import { tz } from '../i18n';
import { ToggleRow } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { clearDisplayCache, configureDisplayCache, displayCacheStatus, setDisplayCacheDirectory, type DisplayCacheStatus } from '../state/displayCache';
import { checkWindowsUpdate, type UpdateStatus } from './updateCheck';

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
      setError(tz('Choose a cache limit between 0 and 64 GiB.', '缓存上限应为 0 至 64 GiB。')); return;
    }
    void updateCache(() => configureDisplayCache(Math.round(n * GiB)));
  };
  const chooseDirectory = () => updateCache(async () => {
    const folder = await platform().pickFolder(tz('Choose display cache folder', '选择显示缓存目录'));
    if (folder !== null) await setDisplayCacheDirectory(folder);
  });
  return <>
    <div className="settings-group">
      <div className="settings-heading">
        <h3>{tz('Engine allocations', '引擎分配')}</h3>
        <HelpTip
          text={tz(
            'This ledger counts engine allocations, not whole process/driver memory; disk suspension is excluded from GPU usage.\nRendering and RAW decoding run serially. Unused GPU buffers return when idle; suspended caches restore on demand.',
            '此账本记录引擎分配，并非整个进程或驱动内存；磁盘暂存不计入 GPU 占用。\n渲染和 RAW 解码依次执行，空闲后自动归还未使用缓冲区，暂停的缓存按需恢复。',
          )}
        />
      </div>
      <dl className="caption" data-testid="memory-ledger">
        <dt>{tz('GPU buffers tracked by the engine', '引擎记录的 GPU 缓冲区')}</dt><dd>{formatBytes(memory?.total_bytes)}</dd>
        <dt>{tz('Decoded sources', '解码输入')}</dt><dd>{formatBytes(memory?.persistent?.source_bytes)}</dd>
        <dt>{tz('Negative cache', '负片缓存')}</dt><dd>{formatBytes(memory?.persistent?.cached_negative_bytes)}</dd>
        <dt>{tz('Print cache', '相纸缓存')}</dt><dd>{formatBytes(memory?.persistent?.cached_view_bytes)}</dd>
        <dt>{tz('Reusable pool', '可回收缓冲池')}</dt><dd>{formatBytes(memory?.pool?.free_bytes)}</dd>
        <dt>{tz('Suspended frames on disk', '暂存到磁盘的画面')}</dt><dd>{formatBytes(memory?.suspended_bytes)}</dd>
      </dl>
    </div>
    {aiStatus && (
      <div className="settings-group" data-testid="ai-memory-group">
        <div className="settings-heading">
          <h3>{tz('Local AI runtime & VRAM', '本地 AI 运行时与显存')}</h3>
          <HelpTip
            text={tz(
              'Shows loaded ONNX Runtime sessions and any resident smart-removal worker process. Unloading releases AI weights cleanly without disturbing photo caches.',
              '显示已加载的 ONNX 模型会话及常驻「智能移除」工作进程。释放 AI 显存不会影响已解码或已渲染的照片缓存。',
            )}
          />
        </div>
        <dl className="caption" data-testid="ai-memory-ledger">
          <dt>{tz('Execution backend', '加速后端')}</dt>
          <dd>{aiStatus.ep_preference} ({aiStatus.available_providers?.join(', ') || tz('unprobed', '未探测')})</dd>
          <dt>{tz('Smart removal worker', '智能移除子进程')}</dt>
          <dd>{aiStatus.smart_worker.running ? tz('Resident in memory', '常驻内存中') : tz('Idle / stopped', '已休眠 / 未运行')}</dd>
          {Object.entries(aiStatus.tasks ?? {}).map(([task, info]) => (
            <div key={task} style={{ display: 'contents' }}>
              <dt>{task}</dt>
              <dd>{info.loaded ? `${tz('Loaded', '已加载')} (${info.provider || info.backend})` : info.configured ? tz('Standby', '待命') : tz('Not configured', '未配置')}</dd>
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
            {tz('Release AI VRAM', '立即释放 AI 显存')}
          </button>
        </div>
      </div>
    )}
    <div className="settings-group">
      <div className="settings-heading">
        <h3>{tz('Display cache on disk', '显示磁盘缓存')}</h3>
        <HelpTip
          text={tz(
            'Recent previews also use up to 128 MiB of memory; clearing removes both memory and disk previews.\nOnly rendered previews are cached (evicted by LRU); originals, edits and exports are stored separately. New previews go into a ClearRoll subfolder.',
            '近期预览另外使用最多 128 MiB 内存；清空会同时清除内存与磁盘预览。\n仅缓存渲染预览（按最近使用清理），原片、编辑参数和导出独立保存。新预览写入 ClearRoll 子目录。',
          )}
        />
      </div>
      {cache ? <>
        {cache.error
          ? <p className="caption" role="status">{tz('Cache folder unavailable. Choose another folder or restore the default.', '缓存目录不可用。请选择其他目录或恢复默认位置。')} {cache.error}</p>
          : <p className="caption">{formatBytes(cache.bytes)} / {formatBytes(cache.cap_bytes)} · {cache.entries} {tz('pictures', '张图片')}</p>}
        <label>{tz('Limit (GiB; 0 disables disk caching)', '上限（GiB；0 关闭磁盘缓存）')}
          <input aria-label={tz('Cache limit', '缓存上限')} type="number" min="0" max="64" step="1" value={limit} onChange={(e) => setLimit(e.target.value)} disabled={busy} style={{ width: 80, marginLeft: 8 }} />
        </label>
        <div className="row" style={{ gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
          <button className="btn" disabled={busy || !!cache.error} onClick={applyLimit}>{tz('Apply limit', '应用上限')}</button>
          <button className="btn" disabled={busy || !!cache.error} onClick={() => void updateCache(clearDisplayCache)}>{tz('Clear display cache', '清空显示缓存')}</button>
          <button className="btn" disabled={busy || !!cache.error} onClick={() => void platform().reveal(cache.path).catch((e) => setError(String(e)))}>{tz('Show folder', '显示目录')}</button>
          <button className="btn" disabled={busy} onClick={() => void chooseDirectory()}>{tz('Choose folder…', '选择目录…')}</button>
          {cache.custom && <button className="btn" disabled={busy} onClick={() => void updateCache(() => setDisplayCacheDirectory(null))}>{tz('Restore default folder', '恢复默认目录')}</button>}
        </div>
        <p className="caption mono" style={{ overflowWrap: 'anywhere' }}>{cache.path}</p>
      </> : <p className="caption">{platform().kind !== 'tauri'
        ? tz('Available in the desktop application.', '此功能在桌面应用中可用。')
        : cacheLoading ? tz('Loading display cache…', '正在加载显示缓存…')
          : tz('Display cache is unavailable.', '显示缓存不可用。')}</p>}
    </div>
    {error && <p className="caption" role="alert">{error}</p>}
  </>;
}

export function UpdateSettings({ version, os }: { version?: string; os?: string }) {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const check = async () => {
    setChecking(true);
    setStatus(await checkWindowsUpdate(version ?? ''));
    setChecking(false);
  };
  return <div className="settings-group">
    <div className="settings-heading">
      <h3>{tz('Windows updates', 'Windows 更新')}</h3>
      <HelpTip
        text={tz(
          'Checks public releases only when pressed. Only a published Windows x64 package counts as an update. No photographs or settings are sent; installation is manual.',
          '仅在点击时检查公开发布。只有已发布的 Windows x64 安装包才视为更新；不发送照片或设置，更新由你手动安装。',
        )}
      />
    </div>
    <button className="btn" disabled={checking || !version || (!!os && !/windows/i.test(os))} onClick={() => void check()}>
      {checking ? tz('Checking…', '正在检查…') : !version ? tz('Loading app version…', '正在读取应用版本…') : tz('Check for Windows updates', '检查 Windows 更新')}
    </button>
    {status && <div className="caption" role="status">
      {status.kind === 'available' || status.kind === 'current' ? <>
        {status.kind === 'available' ? tz('Windows update available', '发现 Windows 更新') : tz('No newer matching Windows release', '没有更新的匹配 Windows 版本')}: {status.version}<br />{status.asset}
        <div><button className="btn" onClick={() => void platform().openUrl(status.url)}>{tz('Open release page', '打开发布页面')}</button></div>
      </> : status.kind === 'unavailable' ? tz('No Windows x64 package was found in the latest 30 releases. A macOS release is not a Windows update.', '最近 30 个发布中未找到 Windows x64 包。macOS 的发布不代表 Windows 有更新。') : `${tz('Check failed', '检查失败')}: ${'reason' in status ? status.reason : ''}`}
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
      <h3>{tz('Command line and agents', '命令行与智能体')}</h3>
      <HelpTip
        text={tz(
          'Off by default. When enabled, local tools can read/edit/export through the same engine with an exclusive workspace lock; no network listener is opened.\nThe command wrapper points to this copy of the app without modifying PATH; reinstall it after moving the app.',
          '默认关闭。开启后，本地工具可通过同一引擎读取/编辑/导出（共用独占工作区锁），不会打开网络监听。\n安装命令不修改 PATH，移动应用位置后请重新安装命令。',
        )}
      />
    </div>
    <ToggleRow label={tz('Allow local command line and agent access', '允许本地命令行及智能体访问')} on={access?.enabled ?? false} disabled={!access || busy}
      onChange={(enabled) => void action(async () => setAccess(await platform().agentAccessSet(enabled) as AgentAccess))} />
    {!access ? <p className="caption">{platform().kind !== 'tauri'
      ? tz('Available in the desktop application.', '此功能在桌面应用中可用。')
      : error ? tz('Could not load local tool settings.', '无法加载本地工具设置。')
        : tz('Loading local tool settings…', '正在加载本地工具设置…')}</p> : <>
      {!access.runtime_available && <p className="caption" role="status">{tz('This build does not include the agent runtime.', '此构建尚未包含智能体运行环境。')}</p>}
      <div className="row" style={{ gap: 8 }}>
        <button className="btn" disabled={busy || !access.runtime_available} onClick={() => void action(async () => { const p = await platform().agentCliInstall(); setNotice(`${tz('Command installed', '已安装命令')}: ${p}`); })}>{tz('Install command', '安装命令')}</button>
        <button className="btn" disabled={busy} onClick={() => void action(async () => { await platform().agentCliUninstall(); setNotice(tz('Managed command removed.', '已移除本应用安装的命令。')); })}>{tz('Remove command', '移除命令')}</button>
      </div>
      <p className="caption mono" style={{ overflowWrap: 'anywhere' }}>{access.executable}</p>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 'calc(12px * var(--ui-scale))', marginTop: 'calc(12px * var(--ui-scale))' }}>
        <details style={{ width: '100%', minWidth: 0 }}>
          <summary style={{ cursor: 'pointer', lineHeight: 1.5, paddingBlock: 'calc(4px * var(--ui-scale))' }}>{tz('MCP configuration', 'MCP 配置')}</summary>
          <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', lineHeight: 1.5, margin: 'calc(8px * var(--ui-scale)) 0 0' }}>{JSON.stringify(access.mcp_config, null, 2)}</pre>
        </details>
        <button className="btn" style={{ height: 'auto', maxWidth: '100%', lineHeight: 1.4, padding: 'calc(6px * var(--ui-scale)) calc(14px * var(--ui-scale))' }} disabled={busy || !access.runtime_available}
          onClick={() => void action(async () => { await navigator.clipboard.writeText(JSON.stringify(access.mcp_config, null, 2)); setNotice(tz('Configuration copied.', '配置已复制。')); })}>{tz('Copy MCP configuration', '复制 MCP 配置')}</button>
      </div>
    </>}
    {notice && <p className="caption" role="status">{notice}</p>}
    {error && <p className="caption" role="alert">{error}</p>}
  </div>;
}
