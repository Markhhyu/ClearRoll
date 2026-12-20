// Dialogs.tsx — Settings (`Windows/SettingsWindow.swift`, the pages this port
// carries), About (licences: CC BY-SA requires the attribution be visible),
// and the engine-failure dialog.

import * as Dialog from '@radix-ui/react-dialog';
import { useCallback, useEffect, useState } from 'react';
import { PillMenu, ToggleRow } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { t } from '../i18n';
import { hostPort } from '../ports/host';
import { restartHost } from '../app/commands';
import { platform, type AppPaths } from '../platform';
export { HostFailure } from './HostFailureDialog';
import { historyJump, recomputeFilmFormat, requestPrint, setPages, useSession, sessionStore } from '../state/session';
import { AI_EP_PREFERENCES, AI_IDLE_TIMEOUT_OPTIONS, INTERFACE_SCALES, PREVIEW_EDGES, settingsStore, useSettings, SETTINGS_DEFAULT } from '../state/settings';
import { CANVAS_SURROUND_LIST, THEME_LIST } from '@shared/theme';
import { featureGate } from '@shared/params';
import { AgentsSettings, MemorySettings, UpdateSettings } from './SettingsPages';
import { PacksSettings } from './PacksSettings';
import { SHORTCUT_GROUPS } from './shortcuts';
import { describeChange } from './history';
import { diagnosticReport } from './diagnosticReport';
import { DiagnosticSettings } from './DiagnosticSettings';
import { NewPhotoDefaultsSettings } from './NewPhotoDefaultsSettings';
import { PhotoVersions } from './PhotoVersions';
import pkg from '../../package.json';

function Frame({ open, onClose, title, children, actions, testId }: { open: boolean; onClose: () => void; title: string; children: React.ReactNode; actions?: React.ReactNode; testId?: string }) {
  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content className="dialog" data-testid={testId} aria-describedby={undefined}>
          <Dialog.Title asChild>
            <h2>{title}</h2>
          </Dialog.Title>
          {children}
          <div className="dialog-actions">
            {actions}
            <Dialog.Close asChild>
              <button className="btn primary">{t('leftRail.done')}</button>
            </Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function SettingsDialog() {
  const open = useSession((s) => s.settingsOpen);
  if (!open) return null;
  return <SettingsDialogContent />;
}

function SettingsDialogContent() {
  const page = useSettings((s) => s.settingsPage);
  const st = useSettings((s) => s);
  const hello = useSession((s) => s.hello);
  const hostState = useSession((s) => s.hostState);
  const packsAutoCheck = useSession((s) => s.packsAutoCheck);
  const handleAutoChecked = useCallback(() => setPages({ packsAutoCheck: false }), []);
  const gate = useSessionGate();
  const [paths, setPaths] = useState<AppPaths | null>(null);
  const [diag, setDiag] = useState<string>('');
  const [diagnosticPaths, setDiagnosticPaths] = useState(false);
  const [diagnosticNotice, setDiagnosticNotice] = useState('');
  useEffect(() => {
    void platform().appPaths().then(setPaths);
    void hostPort()
      .diagnostics()
      .then((d) => setDiag(JSON.stringify(d, null, 1)))
      .catch(() => {});
  }, [page]);
  const set = settingsStore.getState().set;
  return (
    <Frame open onClose={() => setPages({ settingsOpen: false, packsAutoCheck: false })} title={t('dialogs.settings')} testId="settings">
      <div className="tabs">
        {(['general', 'rendering', 'memory', 'diagnostics', 'agents', 'packs'] as const).map((p) => (
          <button key={p} className={page === p ? 'on' : ''} onClick={() => set('settingsPage', p)}>
            {p === 'general' ? t('setTabGeneral') : p === 'rendering' ? t('setTabRendering') : p === 'memory' ? t('setTabMemory') : p === 'agents' ? t('setTabAgents') : p === 'packs' ? t('dialogs.packs') : t('setTabDiagnostics')}
          </button>
        ))}
      </div>
      <div className="dialog-body rail right" style={{ background: 'transparent' }}>
        {page === 'general' && (
          <>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{t('setLanguage')}</h3>
                <HelpTip text={t('setLanguageCaption')} />
              </div>
              <PillMenu
                label={t('setLanguage')}
                value={st.language}
                options={[
                  { value: 'system', label: t('languageFollowSystem') },
                  { value: 'english', label: 'English' },
                  { value: 'simplifiedChinese', label: t('dialogs.simplifiedChineseAutonym') },
                ]}
                onChange={(v) => set('language', v)}
                testId="language"
              />
            </div>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{t('setInterface')}</h3>
                <HelpTip text={`${t('setThemeCaption')}\n${t('setScaleCaption')}`} />
              </div>
              <PillMenu
                label={t('setTheme')}
                value={st.theme}
                options={THEME_LIST.map((item) => ({ value: item.id, label: t(item.label) }))}
                onChange={(v) => set('theme', v)}
                testId="theme"
              />
              <PillMenu
                label={t('dialogs.canvasSurround')}
                value={st.canvasSurround}
                options={CANVAS_SURROUND_LIST.map((item) => ({ value: item.id, label: t(item.label) }))}
                onChange={(v) => set('canvasSurround', v)}
                testId="canvas-surround-select"
              />
              <PillMenu label={t('setScale')} value={st.interfaceScale} options={INTERFACE_SCALES.map((s) => ({ value: s, label: `${s} %` }))} onChange={(v) => set('interfaceScale', v)} />
              <div className="row">
                <button
                  className="btn"
                  onClick={() => {
                    for (const k of [
                      'interfaceScale', 'parametersTab', 'railSoloMode', 'leftCollapsed', 'rightCollapsed',
                      'filmstripCollapsed', 'leftWidth', 'rightWidth', 'collapsedSections',
                      'libraryNavigationCollapsed', 'libraryInfoCollapsed',
                    ] as const) set(k, SETTINGS_DEFAULT[k] as never);
                  }}
                >
                  {t('setResetLayout')}
                </button>
              </div>
            </div>
            <NewPhotoDefaultsSettings />
            <UpdateSettings version={paths?.version} os={paths?.os} onTransfer={() => setPages({ settingsOpen: false, packsAutoCheck: false })} />
          </>
        )}
        {page === 'rendering' && (
          <>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{t('dialogs.preview')}</h3>
                <HelpTip
                  text={t('dialogs.theResolutionEveryInteractiveEditRendersAt')}
                />
              </div>
              <PillMenu
                label={t('dialogs.preview')}
                value={st.previewLongEdge}
                options={PREVIEW_EDGES.map((e) => ({ value: e, label: `${e} px` }))}
                onChange={(v) => {
                  set('previewLongEdge', v);
                  // The live tier's size is a session parameter: send it, render.
                  const sid = sessionStore.getState().engineSession;
                  if (sid) void hostPort().setParams(sid, { preview_long_edge: v }).then(() => requestPrint());
                }}
              />
            </div>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{t('dialogs.batchRendering')}</h3>
                <HelpTip
                  text={t('dialogs.theAppMayUseFewerBackgroundHosts')}
                />
              </div>
              <PillMenu
                label={t('dialogs.renderHosts')}
                value={st.renderPoolWorkers}
                options={[1, 2, 3, 4].map((n) => ({ value: n, label: String(n) }))}
                onChange={(v) => set('renderPoolWorkers', v)}
                testId="render-pool-workers"
              />
              <PillMenu
                label={t('dialogs.gpuMemoryBudget')}
                value={st.renderGpuBudgetGiB}
                options={Array.from({ length: 15 }, (_, i) => i + 2).map((n) => ({ value: n, label: `${n} GiB` }))}
                onChange={(v) => set('renderGpuBudgetGiB', v)}
                testId="render-pool-vram-budget"
              />
              <PillMenu
                label={t('dialogs.renderHostRamBudget')}
                value={st.renderHostBudgetGiB}
                options={Array.from({ length: 31 }, (_, i) => i + 2).map((n) => ({ value: n, label: `${n} GiB` }))}
                onChange={(v) => set('renderHostBudgetGiB', v)}
                testId="render-pool-rss-budget"
              />
            </div>
            <div className="settings-group" data-testid="ai-runtime-settings">
              <div className="settings-heading">
                <h3>{t('dialogs.localAiInference')}</h3>
                <HelpTip
                  text={t('dialogs.controlsLocalOnnxRuntimeExecutionProviderAutomatic')}
                />
              </div>
              <PillMenu
                label={t('dialogs.executionBackend')}
                value={st.aiEpPreference}
                options={AI_EP_PREFERENCES.map((ep) => ({
                  value: ep,
                  label: ep === 'auto' ? t('dialogs.autoRecommended')
                    : ep === 'dml' ? 'DirectML (GPU)'
                    : ep === 'cuda' ? 'CUDA (NVIDIA)'
                    : ep === 'tensorrt' ? 'TensorRT'
                    : ep === 'openvino' ? 'OpenVINO'
                    : 'CPU',
                }))}
                onChange={(v) => set('aiEpPreference', v)}
                testId="ai-ep-preference"
              />
              <PillMenu
                label={t('dialogs.idleVramUnload')}
                value={st.aiIdleTimeoutSecs}
                options={AI_IDLE_TIMEOUT_OPTIONS.map((secs) => ({
                  value: secs,
                  label: secs === 0 ? t('dialogs.never') : `${secs} s`,
                }))}
                onChange={(v) => set('aiIdleTimeoutSecs', v)}
                testId="ai-idle-timeout"
              />
              <label className="row" style={{ gap: 8, alignItems: 'center', marginTop: 6 }}>
                <span className="caption" style={{ minWidth: 110 }}>{t('dialogs.smartCliPath')}</span>
                <input
                  type="text"
                  className="input"
                  data-testid="ai-smart-cli-path"
                  value={st.aiSmartCliPath}
                  placeholder={t('dialogs.optionalPathToSdCliExe')}
                  onChange={(e) => set('aiSmartCliPath', e.target.value)}
                  style={{ flex: 1, minWidth: 0 }}
                />
              </label>
              <label className="row" style={{ gap: 8, alignItems: 'center', marginTop: 6 }}>
                <span className="caption" style={{ minWidth: 110 }}>{t('dialogs.smartModelPath')}</span>
                <input
                  type="text"
                  className="input"
                  data-testid="ai-smart-model-path"
                  value={st.aiSmartModelPath}
                  placeholder={t('dialogs.optionalPathToGgufSafetensors')}
                  onChange={(e) => set('aiSmartModelPath', e.target.value)}
                  style={{ flex: 1, minWidth: 0 }}
                />
              </label>
            </div>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{t('dialogs.filmEffects')}</h3>
                <HelpTip
                  text={t('dialogs.cropReMapsTheFrameWhetherCropping')}
                />
              </div>
              <ToggleRow
                label={t('dialogs.cropReMapsTheFrame')}
                on={st.recalculateEffectsAfterCrop}
                onChange={(v) => {
                  set('recalculateEffectsAfterCrop', v);
                  queueMicrotask(recomputeFilmFormat);
                }}
              />
              <ToggleRow label={t('dialogs.decoupleEffects')} on={st.decoupleEffects} onChange={(v) => set('decoupleEffects', v)} />
            </div>
            <div className="settings-group">
              <h3>{t('printDigitalIntermediate')}</h3>
              <ToggleRow
                label={t('dialogs.blueCompensation')}
                on={st.diBlueCompensation}
                disabled={!gate.digitalIntermediate}
                reason={t('dialogs.theDigitalIntermediateIsNotAvailableWith')}
                onChange={(v) => {
                  set('diBlueCompensation', v);
                  const s = sessionStore.getState();
                  sessionStore.setState({ gate: featureGate(s.unsupported, v, s.hello?.view_options?.includes('no_film') ?? false) });
                }}
              />
            </div>
          </>
        )}
        {page === 'diagnostics' && (
          <>
            <DiagnosticSettings paths={paths} hello={hello} includePaths={diagnosticPaths} />
            <div className="settings-group">
              <h3>{t('dialogs.thisSession')}</h3>
              <div className="caption">
                {t('dialogs.app')}: {paths?.version ?? '—'} · {paths?.os ?? ''}
                <br />
                {t('dialogs.engine')}: {hello ? `${hello.host_version} — ${hello.build_info}` : hostState.phase}
                <br />
                GPU: {hello?.backend?.device_name ?? '—'} ({hello?.backend?.api ?? '—'}) · {t('dialogs.renderCore')}: {String(hello?.capabilities?.backend?.render_core ?? '—')}
                <br />
                {t('dialogs.notAvailableHere')}: {(hello?.capabilities?.backend?.unsupported_features as string[] | undefined)?.join(', ') || '—'}
              </div>
            </div>
            <div className="settings-group">
              <h3>{t('dialogs.logsAndSettings')}</h3>
              <div className="caption mono">
                {t('dialogs.logs')}: {paths?.logs}
                <br />
                {t('dialogs.sidecars')}: {paths?.sidecars}
              </div>
              <div className="row" style={{ gap: 8 }}>
                <button className="btn" onClick={() => paths && void platform().reveal(paths.logs)}>
                  {t('dialogs.showLogs')}
                </button>
                <button className="btn" onClick={() => paths && void platform().reveal(paths.sidecars)}>
                  {t('dialogs.showSidecars')}
                </button>
                <button className="btn" onClick={() => void restartHost()}>
                  {t('dialogs.restartEngine')}
                </button>
              </div>
            </div>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{t('dialogs.shareDiagnostics')}</h3>
                <HelpTip text={t('dialogs.offByDefaultTheBasicReportContains')} />
              </div>
              <ToggleRow label={t('dialogs.includeLocalPathsAndEngineLogs')} on={diagnosticPaths} onChange={setDiagnosticPaths} />
              <div className="row" style={{ gap: 8 }}>
                <button className="btn" onClick={() => {
                  void hostPort().diagnostics().then((d) => { setDiag(JSON.stringify(d, null, 1)); setDiagnosticNotice(''); }).catch((e) => setDiagnosticNotice(String(e)));
                }}>{t('dialogs.refresh')}</button>
                <button className="btn" onClick={() => {
                  void Promise.all([hostPort().diagnostics(), hostPort().memoryReport().catch(() => null)]).then(async ([d, memory]) => {
                    await navigator.clipboard.writeText(JSON.stringify(diagnosticReport(paths, hello, d, diagnosticPaths, memory), null, 2));
                    setDiagnosticNotice(t('dialogs.diagnosticsCopied'));
                  }).catch((e) => setDiagnosticNotice(String(e)));
                }}>{t('dialogs.copyDiagnostics')}</button>
              </div>
              {diagnosticNotice && <p className="caption" role="status">{diagnosticNotice}</p>}
            </div>
            <div className="settings-group">
              <h3>{t('dialogs.engineHost')}</h3>
              <div className="mono" style={{ maxHeight: 180, overflow: 'auto' }}>
                {diag}
              </div>
            </div>
          </>
        )}
        {page === 'memory' && <MemorySettings />}
        {page === 'agents' && <AgentsSettings />}
        {page === 'packs' && <PacksSettings autoCheck={packsAutoCheck} onAutoChecked={handleAutoChecked} />}
      </div>
    </Frame>
  );
}

function useSessionGate() {
  return useSession((s) => s.gate);
}

export function AboutDialog() {
  const open = useSession((s) => s.aboutOpen);
  const [texts, setTexts] = useState<{ name: string; body: string }[]>([]);
  const [paths, setPaths] = useState<AppPaths | null>(null);
  useEffect(() => {
    if (!open) return;
    void platform().appPaths().then(setPaths);
    void Promise.all(
      ['ClearRoll-GPL-3.0.txt', 'Profiles-and-LUTs-CC-BY-SA-4.0.txt', 'README.txt'].map(async (name) => {
        try {
          const r = await fetch('assets/licenses/' + name);
          return { name, body: r.ok ? await r.text() : '' };
        } catch {
          return { name, body: '' };
        }
      }),
    ).then(setTexts);
  }, [open]);
  return (
    <Frame open={open} onClose={() => setPages({ aboutOpen: false })} title="ClearRoll" testId="about">
      <div className="dialog-body">
        <p>
          {t('dialogs.version')} {paths?.version ?? pkg.version} — {t('dialogs.filmAndPrintEmulationBuiltOnThe')}
        </p>
        <p className="caption">
          {t('dialogs.clearrollIsFreeSoftwareUnderTheGnu')}
        </p>
        {texts.map((x) => (
          <details key={x.name}>
            <summary>{x.name}</summary>
            <div className="mono" style={{ maxHeight: 200, overflow: 'auto' }}>
              {x.body || t('dialogs.notBundledInThisBuild')}
            </div>
          </details>
        ))}
      </div>
    </Frame>
  );
}

// ------------------------------------------------------- keyboard reference

/** The `?` page: every shortcut the table in keys.ts honours, grouped like the
 *  menus. Pure reference — changing behaviour means changing keys.ts too. */
export function ShortcutsDialog() {
  const open = useSession((s) => s.shortcutsOpen);
  return (
    <Frame open={open} onClose={() => setPages({ shortcutsOpen: false })} title={t('dialogs.keyboardShortcuts')} testId="shortcuts">
      <div className="shortcut-groups">
        {SHORTCUT_GROUPS.map((g) => (
          <section key={g.label} className="shortcut-group">
            <h3>{t(g.label)}</h3>
            {g.items.map((it) => (
              <div key={it.keys} className="shortcut-row">
                <kbd>{it.keys}</kbd>
                <span>{t(it.label)}</span>
              </div>
            ))}
          </section>
        ))}
      </div>
      <p className="caption">{t('dialogs.shortcutsForThePhotoEditorLibraryAnd')}</p>
    </Frame>
  );
}

// ------------------------------------------------------------- history page

/** The Ctrl+H page: every undo step of the open frame, newest first. Picking a
 *  row jumps the session to that snapshot (Redo replays from there). */
export function HistoryDialog() {
  const open = useSession((s) => s.historyOpen);
  const undo = useSession((s) => s.undo);
  const catalog = useSession((s) => s.catalog);
  const stockName = (id: string) => catalog.stock(id)?.name ?? id;
  const steps = undo.map((entry, index) => ({
    index,
    label: describeChange(index > 0 ? undo[index - 1]! : null, entry, stockName),
  }));
  steps.push({ index: undo.length, label: t('dialogs.currentState') });
  const rows = [...steps].reverse();
  return (
    <Frame open={open} onClose={() => setPages({ historyOpen: false })} title={t('dialogs.history')} testId="history">
      <PhotoVersions />
      <div className="history-list">
        {rows.map((row) => (
          <button
            key={row.index}
            type="button"
            className={row.index === undo.length ? 'history-row is-current' : 'history-row'}
            disabled={row.index === undo.length || row.index >= undo.length}
            onClick={() => {
              if (row.index < undo.length) historyJump(row.index);
            }}
          >
            <span className="history-index">{row.index === undo.length ? '•' : row.index + 1}</span>
            <span className="history-label">{row.label}</span>
          </button>
        ))}
      </div>
      <p className="caption">
        {t('dialogs.everyEditInThisSessionIsListed')}
      </p>
    </Frame>
  );
}
