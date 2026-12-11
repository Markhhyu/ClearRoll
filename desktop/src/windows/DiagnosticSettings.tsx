import { useEffect, useState } from 'react';
import { PillMenu, ToggleRow } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { hostPort } from '../ports/host';
import { poolPort } from '../ports/pool';
import { platform, type AppPaths } from '../platform';
import { packPort } from '../ports/packs';
import { getTelemetrySnapshot } from '../state/telemetry';
import { t } from '../i18n';
import { diagnosticReport } from './diagnosticReport';

interface DiagnosticConfig {
  level: 'error' | 'info' | 'debug'; per_node: boolean; export_job_log: boolean;
  days: number; megabytes: number; files: number; directory: string | null;
}
interface DiagnosticStatus {
  settings: DiagnosticConfig; directory: string; cleanup_error: string | null;
  previous_session: { clean_exit?: boolean } | null;
}
export function DiagnosticSettings({ paths, hello, includePaths }: { paths: AppPaths | null; hello: unknown; includePaths: boolean }) {
  const [status, setStatus] = useState<DiagnosticStatus | null>(null);
  const [draft, setDraft] = useState<DiagnosticConfig | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true;
    if (platform().kind === 'tauri') void platform().diagnosticsGet().then((v) => {
      const s = v as DiagnosticStatus;
      if (alive) { setStatus(s); setDraft(s.settings); }
    }).catch((e) => { if (alive) setError(String(e)); });
    return () => { alive = false; };
  }, []);
  const action = async (fn: () => Promise<void>) => {
    setBusy(true); setError(''); setNotice(''); try { await fn(); } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };
  const save = async (settings: DiagnosticConfig) => {
    const s = await platform().diagnosticsSet(settings) as DiagnosticStatus; setStatus(s); setDraft(s.settings);
    setNotice(t('diagnosticSettings.savedHostVerbosityAndNodeTimingsApply'));
  };
  const bundle = () => void action(async () => {
    const path = await platform().pickSave(t('diagnosticSettings.saveDiagnosticBundle'), 'ClearRoll-diagnostics.zip', 'zip');
    if (!path) return;
    const [d, memory, pool, packs] = await Promise.all([
      hostPort().diagnostics(),
      hostPort().memoryReport().catch(() => null),
      poolPort().state().catch(() => null),
      packPort().list().catch(() => null),
    ]);
    const summary = diagnosticReport(paths, hello, d, includePaths, memory, {
      pool,
      packs,
      telemetry: getTelemetrySnapshot(),
    });
    const result = await platform().diagnosticsSaveBundle(path, summary, includePaths);
    setNotice(`${t('diagnosticSettings.saved')}: ${result}`);
  });
  return <>
    <div className="settings-group">
      <div className="settings-heading">
        <h3>{t('diagnosticSettings.recordingDiagnostics')}</h3>
        <HelpTip
          text={t('diagnosticSettings.perNodeGpuTimingsAddSynchronizationOverhead')}
        />
      </div>
      {draft && status ? <>
        <PillMenu label={t('diagnosticSettings.logLevel')} value={draft.level} options={[
          { value: 'error', label: t('diagnosticSettings.errors') }, { value: 'info', label: t('diagnosticSettings.normal') }, { value: 'debug', label: t('diagnosticSettings.debug') },
        ].filter((o) => !draft.per_node || o.value !== 'error')} onChange={(level) => { if (!busy) void action(() => save({ ...draft, level: level as DiagnosticConfig['level'] })); }} />
        <ToggleRow label={t('diagnosticSettings.perNodeGpuTimings')} on={draft.per_node} disabled={busy}
          onChange={(per_node) => void action(() => save({ ...draft, per_node, level: per_node && draft.level === 'error' ? 'info' : draft.level }))} />
        <ToggleRow label={t('diagnosticSettings.writeAJobLogBesideExports')} on={draft.export_job_log} disabled={busy}
          onChange={(export_job_log) => void action(() => save({ ...draft, export_job_log }))} />
        <p className="caption">{status.previous_session?.clean_exit === false ? t('diagnosticSettings.thePreviousSessionDidNotRecordA') : status.previous_session?.clean_exit === true ? t('diagnosticSettings.thePreviousSessionExitedCleanly') : t('diagnosticSettings.noPreviousSessionRecord')}</p>
      </> : <p className="caption">{platform().kind !== 'tauri'
        ? t('diagnosticSettings.availableInTheDesktopApplication')
        : error ? t('diagnosticSettings.couldNotLoadDiagnosticSettings')
          : t('diagnosticSettings.loadingDiagnosticSettings')}</p>}
    </div>
    {draft && status && <div className="settings-group">
      <div className="settings-heading">
        <h3>{t('diagnosticSettings.logRetention')}</h3>
        <HelpTip
          text={t('diagnosticSettings.oldestOwnedLogFilesAreRemovedAt')}
        />
      </div>
      {([['days', 1, 365, t('diagnosticSettings.days')], ['megabytes', 10, 10000, 'MB'], ['files', 1, 500, t('diagnosticSettings.files')]] as const).map(([key, min, max, label]) =>
        <label key={key} className="row" style={{ justifyContent: 'space-between' }}>{label}<input aria-label={label} type="number" min={min} max={max} disabled={busy}
          value={Number.isNaN(draft[key]) ? '' : draft[key]} onChange={(e) => setDraft({ ...draft, [key]: e.target.value === '' ? NaN : Number(e.target.value) })} style={{ width: 90 }} /></label>)}
      <div className="row" style={{ gap: 8 }}>
        <button className="btn" disabled={busy} onClick={() => void action(() => save(draft))}>{t('diagnosticSettings.applyRetention')}</button>
        <button className="btn" disabled={busy} onClick={() => void action(async () => { const count = await platform().diagnosticsClearLogs(); setNotice(`${t('diagnosticSettings.logsRemoved')}: ${count}`); })}>{t('diagnosticSettings.clearOldLogs')}</button>
      </div>
      <p className="caption mono" style={{ overflowWrap: 'anywhere' }}>{status.directory}</p>
      {draft.directory && draft.directory !== status.directory && <p className="caption mono">{t('diagnosticSettings.nextLaunch')}: {draft.directory}</p>}
      <button className="btn" disabled={busy} onClick={() => void action(async () => { const directory = await platform().pickFolder(t('diagnosticSettings.chooseLogDirectory')); if (directory) await save({ ...draft, directory }); })}>{t('diagnosticSettings.chooseLogDirectory2')}</button>
      {status.cleanup_error && <p className="caption" role="alert">{status.cleanup_error}</p>}
    </div>}
    <div className="settings-group">
      <div className="settings-heading">
        <h3>{t('diagnosticSettings.diagnosticBundle')}</h3>
        <HelpTip
          text={t('diagnosticSettings.savesOneLocalZipWithVersionsSettings')}
        />
      </div>
      <button className="btn" disabled={busy || !status} onClick={bundle}>{t('diagnosticSettings.saveDiagnosticBundle2')}</button>
    </div>
    {notice && <p className="caption" role="status">{notice}</p>}
    {error && <p className="caption" role="alert">{error}</p>}
  </>;
}
