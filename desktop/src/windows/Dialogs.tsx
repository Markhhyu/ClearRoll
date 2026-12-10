// Dialogs.tsx — Settings (`Windows/SettingsWindow.swift`, the pages this port
// carries), About (licences: CC BY-SA requires the attribution be visible),
// and the engine-failure dialog.

import * as Dialog from '@radix-ui/react-dialog';
import { useCallback, useEffect, useState } from 'react';
import { PillMenu, ToggleRow } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { t, tz } from '../i18n';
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
              <button className="btn primary">{tz('Done', '完成')}</button>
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
    <Frame open onClose={() => setPages({ settingsOpen: false, packsAutoCheck: false })} title={tz('Settings', '设置')} testId="settings">
      <div className="tabs">
        {(['general', 'rendering', 'memory', 'diagnostics', 'agents', 'packs'] as const).map((p) => (
          <button key={p} className={page === p ? 'on' : ''} onClick={() => set('settingsPage', p)}>
            {p === 'general' ? t('setTabGeneral') : p === 'rendering' ? t('setTabRendering') : p === 'memory' ? tz('Memory', '内存') : p === 'agents' ? tz('Agents', '智能体') : p === 'packs' ? tz('Packs', '内容包') : t('setTabDiagnostics')}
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
                  { value: 'simplifiedChinese', label: '简体中文 (zh-Hans)' },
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
                options={THEME_LIST.map((item) => ({ value: item.id, label: tz(item.en, item.zh) }))}
                onChange={(v) => set('theme', v)}
                testId="theme"
              />
              <PillMenu
                label={tz('Canvas surround', '审片背景灰度')}
                value={st.canvasSurround}
                options={CANVAS_SURROUND_LIST.map((item) => ({ value: item.id, label: tz(item.en, item.zh) }))}
                onChange={(v) => set('canvasSurround', v)}
                testId="canvas-surround-select"
              />
              <PillMenu label={t('setScale')} value={st.interfaceScale} options={INTERFACE_SCALES.map((s) => ({ value: s, label: `${s} %` }))} onChange={(v) => set('interfaceScale', v)} />
              <div className="row">
                <button
                  className="btn"
                  onClick={() => {
                    for (const k of ['interfaceScale', 'parametersTab', 'railSoloMode', 'leftCollapsed', 'rightCollapsed', 'filmstripCollapsed', 'leftWidth', 'rightWidth', 'collapsedSections'] as const) set(k, SETTINGS_DEFAULT[k] as never);
                  }}
                >
                  {t('setResetLayout')}
                </button>
              </div>
            </div>
            <NewPhotoDefaultsSettings />
            <UpdateSettings version={paths?.version} os={paths?.os} />
          </>
        )}
        {page === 'rendering' && (
          <>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{tz('Preview', '预览')}</h3>
                <HelpTip
                  text={tz(
                    "The resolution every interactive edit renders at. The frame's own resolution is rendered separately once an edit settles, so this trades responsiveness while dragging against nothing in the finished picture.",
                    '每次交互编辑的渲染分辨率。编辑停下后会另外按照片本身的分辨率渲染，所以这里只是拖动时的流畅度，与最终画面无关。',
                  )}
                />
              </div>
              <PillMenu
                label={tz('Preview', '预览')}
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
                <h3>{tz('Batch rendering', '批量渲染')}</h3>
                <HelpTip
                  text={tz(
                    'The app may use fewer background hosts than requested. It estimates demand from the largest photo and reserves room for the editor. If sizing data is missing, export uses the main host only.',
                    '应用可能会少启动几个后台宿主。它按最大照片估算开销，并为编辑器预留空间。缺少估算所需信息时，只用主宿主导出。',
                  )}
                />
              </div>
              <PillMenu
                label={tz('Render hosts', '渲染进程')}
                value={st.renderPoolWorkers}
                options={[1, 2, 3, 4].map((n) => ({ value: n, label: String(n) }))}
                onChange={(v) => set('renderPoolWorkers', v)}
                testId="render-pool-workers"
              />
              <PillMenu
                label={tz('GPU memory budget', '显存预算')}
                value={st.renderGpuBudgetGiB}
                options={Array.from({ length: 15 }, (_, i) => i + 2).map((n) => ({ value: n, label: `${n} GiB` }))}
                onChange={(v) => set('renderGpuBudgetGiB', v)}
                testId="render-pool-vram-budget"
              />
              <PillMenu
                label={tz('Render-host RAM budget', '渲染宿主内存预算')}
                value={st.renderHostBudgetGiB}
                options={Array.from({ length: 31 }, (_, i) => i + 2).map((n) => ({ value: n, label: `${n} GiB` }))}
                onChange={(v) => set('renderHostBudgetGiB', v)}
                testId="render-pool-rss-budget"
              />
            </div>
            <div className="settings-group" data-testid="ai-runtime-settings">
              <div className="settings-heading">
                <h3>{tz('Local AI inference', '本地 AI 推理')}</h3>
                <HelpTip
                  text={tz(
                    'Controls local ONNX Runtime execution provider, automatic idle VRAM release, and optional local smart-removal weights (sd-cli + GGUF/safetensors).',
                    '配置本机 ONNX Runtime 加速后端、空闲自动释放显存超时，以及可选的复杂场景「智能移除」本地 sd-cli / GGUF 模型路径。',
                  )}
                />
              </div>
              <PillMenu
                label={tz('Execution backend', '加速后端')}
                value={st.aiEpPreference}
                options={AI_EP_PREFERENCES.map((ep) => ({
                  value: ep,
                  label: ep === 'auto' ? tz('Auto (recommended)', '自动选择（推荐）')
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
                label={tz('Idle VRAM unload', '空闲显存释放')}
                value={st.aiIdleTimeoutSecs}
                options={AI_IDLE_TIMEOUT_OPTIONS.map((secs) => ({
                  value: secs,
                  label: secs === 0 ? tz('Never', '不自动释放') : `${secs} s`,
                }))}
                onChange={(v) => set('aiIdleTimeoutSecs', v)}
                testId="ai-idle-timeout"
              />
              <label className="row" style={{ gap: 8, alignItems: 'center', marginTop: 6 }}>
                <span className="caption" style={{ minWidth: 110 }}>{tz('Smart CLI path', 'sd-cli 路径')}</span>
                <input
                  type="text"
                  className="input"
                  data-testid="ai-smart-cli-path"
                  value={st.aiSmartCliPath}
                  placeholder={tz('Optional: path to sd-cli.exe', '可选：本地 sd-cli.exe 路径')}
                  onChange={(e) => set('aiSmartCliPath', e.target.value)}
                  style={{ flex: 1, minWidth: 0 }}
                />
              </label>
              <label className="row" style={{ gap: 8, alignItems: 'center', marginTop: 6 }}>
                <span className="caption" style={{ minWidth: 110 }}>{tz('Smart model path', '智能权重路径')}</span>
                <input
                  type="text"
                  className="input"
                  data-testid="ai-smart-model-path"
                  value={st.aiSmartModelPath}
                  placeholder={tz('Optional: path to .gguf / .safetensors', '可选：本地 .gguf / .safetensors 权重路径')}
                  onChange={(e) => set('aiSmartModelPath', e.target.value)}
                  style={{ flex: 1, minWidth: 0 }}
                />
              </label>
            </div>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{tz('Film effects', '胶片效果')}</h3>
                <HelpTip
                  text={tz(
                    'Crop re-maps the frame: whether cropping changes physical scale of grain, halation and glare (off keeps true negative scale).\nDecouple effects: shows strength sliders per effect without changing any picture.',
                    '裁剪重新映射画幅：裁剪是否改变颗粒、光晕与耀光的物理尺度（默认关闭更符合真实物理）。\n分离效果强度：在开关旁显示独立强度滑块，仅切换显示，不改变任何画面。',
                  )}
                />
              </div>
              <ToggleRow
                label={tz('Crop re-maps the frame', '裁剪重新映射画幅')}
                on={st.recalculateEffectsAfterCrop}
                onChange={(v) => {
                  set('recalculateEffectsAfterCrop', v);
                  queueMicrotask(recomputeFilmFormat);
                }}
              />
              <ToggleRow label={tz('Decouple effects', '分离效果强度')} on={st.decoupleEffects} onChange={(v) => set('decoupleEffects', v)} />
            </div>
            <div className="settings-group">
              <h3>{tz('Digital Intermediate', '数字中间片')}</h3>
              <ToggleRow
                label={tz('Blue compensation', '蓝色补偿')}
                on={st.diBlueCompensation}
                disabled={!gate.digitalIntermediate}
                reason={tz('The Digital Intermediate is not available with this engine yet.', '此引擎暂不支持数字中间片。')}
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
              <h3>{tz('This session', '本次会话')}</h3>
              <div className="caption">
                {tz('App', '应用')}: {paths?.version ?? '—'} · {paths?.os ?? ''}
                <br />
                {tz('Engine', '引擎')}: {hello ? `${hello.host_version} — ${hello.build_info}` : hostState.phase}
                <br />
                GPU: {hello?.backend?.device_name ?? '—'} ({hello?.backend?.api ?? '—'}) · {tz('Render core', '渲染核心')}: {String(hello?.capabilities?.backend?.render_core ?? '—')}
                <br />
                {tz('Not available here', '此处不可用')}: {(hello?.capabilities?.backend?.unsupported_features as string[] | undefined)?.join(', ') || '—'}
              </div>
            </div>
            <div className="settings-group">
              <h3>{tz('Logs and settings', '日志与设置')}</h3>
              <div className="caption mono">
                {tz('Logs', '日志')}: {paths?.logs}
                <br />
                {tz('Sidecars', '设置文件')}: {paths?.sidecars}
              </div>
              <div className="row" style={{ gap: 8 }}>
                <button className="btn" onClick={() => paths && void platform().reveal(paths.logs)}>
                  {tz('Show logs', '显示日志')}
                </button>
                <button className="btn" onClick={() => paths && void platform().reveal(paths.sidecars)}>
                  {tz('Show sidecars', '显示设置文件')}
                </button>
                <button className="btn" onClick={() => void restartHost()}>
                  {tz('Restart engine', '重启引擎')}
                </button>
              </div>
            </div>
            <div className="settings-group">
              <div className="settings-heading">
                <h3>{tz('Share diagnostics', '分享诊断')}</h3>
                <HelpTip text={tz('Off by default. The basic report contains versions, GPU and capability information. Paths and logs may contain file names; nothing is uploaded automatically.', '默认关闭。基本报告包含版本、显卡及能力信息；路径和日志可能包含文件名，不会自动上传任何内容。')} />
              </div>
              <ToggleRow label={tz('Include local paths and engine logs', '包含本地路径和引擎日志')} on={diagnosticPaths} onChange={setDiagnosticPaths} />
              <div className="row" style={{ gap: 8 }}>
                <button className="btn" onClick={() => {
                  void hostPort().diagnostics().then((d) => { setDiag(JSON.stringify(d, null, 1)); setDiagnosticNotice(''); }).catch((e) => setDiagnosticNotice(String(e)));
                }}>{tz('Refresh', '刷新')}</button>
                <button className="btn" onClick={() => {
                  void Promise.all([hostPort().diagnostics(), hostPort().memoryReport().catch(() => null)]).then(async ([d, memory]) => {
                    await navigator.clipboard.writeText(JSON.stringify(diagnosticReport(paths, hello, d, diagnosticPaths, memory), null, 2));
                    setDiagnosticNotice(tz('Diagnostics copied.', '诊断信息已复制。'));
                  }).catch((e) => setDiagnosticNotice(String(e)));
                }}>{tz('Copy diagnostics', '复制诊断信息')}</button>
              </div>
              {diagnosticNotice && <p className="caption" role="status">{diagnosticNotice}</p>}
            </div>
            <div className="settings-group">
              <h3>{tz('Engine host', '引擎进程')}</h3>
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
          {tz('Version', '版本')} {paths?.version ?? pkg.version} — {tz('film and print emulation built on the spektrafilm engine.', '基于 spektrafilm 引擎的胶片与相纸模拟。')}
        </p>
        <p className="caption">
          {tz(
            'ClearRoll is free software under the GNU GPL, version 3 or later. The film and paper profiles are licensed CC BY-SA 4.0; their attribution follows.',
            'ClearRoll 是依据 GNU GPL 第 3 版或更新版本发布的自由软件。胶片与相纸的特性数据依据 CC BY-SA 4.0 授权，署名如下。',
          )}
        </p>
        {texts.map((x) => (
          <details key={x.name}>
            <summary>{x.name}</summary>
            <div className="mono" style={{ maxHeight: 200, overflow: 'auto' }}>
              {x.body || tz('(not bundled in this build)', '（此版本未附带）')}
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
    <Frame open={open} onClose={() => setPages({ shortcutsOpen: false })} title={tz('Keyboard shortcuts', '键盘快捷键')} testId="shortcuts">
      <div className="shortcut-groups">
        {SHORTCUT_GROUPS.map((g) => (
          <section key={g.en} className="shortcut-group">
            <h3>{tz(g.en, g.zh)}</h3>
            {g.items.map((it) => (
              <div key={it.keys} className="shortcut-row">
                <kbd>{it.keys}</kbd>
                <span>{tz(it.en, it.zh)}</span>
              </div>
            ))}
          </section>
        ))}
      </div>
      <p className="caption">{tz('Shortcuts for the photo editor. Library and Develop pages keep their own keys while focused.', '照片编辑器的快捷键；图库页与修改页在聚焦时使用各自的按键。')}</p>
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
  steps.push({ index: undo.length, label: tz('Current state', '当前状态') });
  const rows = [...steps].reverse();
  return (
    <Frame open={open} onClose={() => setPages({ historyOpen: false })} title={tz('History', '历史记录')} testId="history">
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
        {tz(
          'Every edit in this session is listed here; choosing an earlier step keeps its result editable, and Redo (Ctrl+Shift+Z) replays forward.',
          '这里列出本次会话的每一处编辑；选择较早的步骤仍可继续修改，重做（Ctrl+Shift+Z）会向后重放。',
        )}
      </p>
    </Frame>
  );
}
