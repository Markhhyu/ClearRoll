// RetouchSection.tsx — RightRail panel for non-destructive pre-film object removal.
// Workflow: paint multiple strokes across target objects, then click Apply.

import { useEffect } from 'react';
import type { RetouchOp } from '@shared/retouch';
import { ScrubSlider, Section, ToggleRow } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { useI18n } from '../i18n';
import { settingsStore, useSettings } from '../state/settings';
import {
  applyRetouchDraft,
  cancelRetouch,
  clearAllRetouchOps,
  clearRetouchDraft,
  deleteRetouchOp,
  regenerateRetouchOp,
  setPages,
  setRetouchActive,
  setRetouchHighlight,
  toggleRetouchOp,
  undoRetouchDraftStroke,
  updateRetouchDraft,
  useSession,
} from '../state/session';

const EMPTY_OPS: RetouchOp[] = [];

export function RetouchSection() {
  const { tz } = useI18n();
  const pair = useSession((s) => !!s.pair);
  const canRetouch = useSession((s) => !!s.selection && !!s.engineSession && !s.batchExporting && !s.pair);
  const ops = useSession((s) => s.sidecar.retouch) ?? EMPTY_OPS;
  const active = useSession((s) => s.retouchActive);
  const draft = useSession((s) => s.retouchDraft);
  const busy = useSession((s) => s.retouchBusy);
  const progress = useSession((s) => s.retouchProgress);
  const error = useSession((s) => s.retouchError);
  const hello = useSession((s) => s.hello);
  const fastInstalled = useSession((s) => s.inpaintFastModelInstalled);
  const smartInstalled = useSession((s) => s.inpaintSmartModelInstalled);
  const segInstalled = useSession((s) => s.segmentationModelInstalled);
  const noFilm = useSession((s) => s.sidecar.noFilm);
  const gateNoFilm = useSession((s) => s.gate.noFilm);
  const aiSmartModelPath = useSettings((s) => s.aiSmartModelPath);
  const collapsed = useSettings((s) => !!s.collapsedSections.retouch);
  useEffect(() => () => { setRetouchActive(false); }, [collapsed, canRetouch]);
  const smartReady = smartInstalled || Boolean(aiSmartModelPath.trim()) || Boolean(hello?.ai_runtime?.smart_worker_configured);

  const positiveStrokes = draft.strokes.filter((s) => !s.erase).length;
  const pct = (v: number) => `${Math.round(v * 100)}%`;

  return (
    <Section
      id="retouch"
      title={tz('Object Removal · Retouch', '涂抹消除 · 物体移除')}
      help={tz(
        'Non-destructive AI object removal runs linearly before film simulation so removed areas receive authentic film colour and grain, while pixels outside your strokes stay bit-identical.',
        '非破坏性 AI 消除会在胶片模拟之前运行：消除区域自动融入胶片色彩与颗粒，且涂抹范围外 100% 保留原图画质，随时可开关与撤销。',
      )}
      trailing={ops.length > 0 ? String(ops.filter((o) => o.enabled).length) : undefined}
      onReset={() => { void clearAllRetouchOps(); }}
      resetHelp={tz('Remove all retouch edits', '清除全部消除记录')}
      resetEnabled={ops.length > 0 && !busy}
    >
      {pair ? (
        <p className="caption" data-testid="retouch-pair-hint">
          {tz('Object removal is available for single photos only.', '涂抹消除仅支持单张照片，请在单张原图上使用。')}
        </p>
      ) : (
        <>
          <div className="segmented" role="tablist" style={{ padding: '0 0 6px' }}>
            <button
              type="button"
              role="tab"
              aria-selected={draft.mode === 'fast'}
              className={draft.mode === 'fast' ? 'on' : ''}
              data-testid="retouch-mode-fast"
              disabled={busy}
              onClick={() => updateRetouchDraft({ mode: 'fast' })}
            >
              {tz('Fast erase', '快速移除')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={draft.mode === 'smart'}
              className={draft.mode === 'smart' ? 'on' : ''}
              data-testid="retouch-mode-smart"
              disabled={busy}
              title={tz('Generative complex removal (crowds, shadows)', '复杂场景生成移除（人群/大垃圾堆/去阴影）')}
              onClick={() => updateRetouchDraft({ mode: 'smart' })}
            >
              {tz('Smart erase', '智能移除')}
            </button>
          </div>

          {draft.mode === 'fast' && !fastInstalled && (
            <div className="inline-action-tip" style={{ marginBottom: 6 }}>
              <button
                type="button"
                className="btn"
                data-testid="retouch-install-fast-pack"
                onClick={() => {
                  settingsStore.getState().set('settingsPage', 'packs');
                  setPages({ settingsOpen: true, packsAutoCheck: true });
                }}
              >
                {tz('Install removal model', '安装消除模型包')}
              </button>
              <HelpTip
                text={tz(
                  'Big-LaMa FP16 (~100 MB) runs locally on your GPU without hallucinating extra objects.',
                  'Big-LaMa FP16（约 100 MB）可在本机显卡毫秒级运行，不会额外脑补无关物体。',
                )}
              />
            </div>
          )}

          {draft.mode === 'smart' && !smartReady && (
            <div className="inline-action-tip" data-testid="retouch-smart-setup-tip" style={{ marginBottom: 6 }}>
              <button
                type="button"
                className="btn"
                data-testid="retouch-configure-smart"
                onClick={() => {
                  settingsStore.getState().set('settingsPage', 'rendering');
                  setPages({ settingsOpen: true });
                }}
              >
                {tz('Configure smart engine', '配置智能引擎')}
              </button>
              <HelpTip
                text={tz(
                  'Install an inpaint-smart GGUF model pack or set your local sd-cli + GGUF model path in Settings → Rendering.',
                  '在「设置 → 渲染」配置本地 sd-cli 与 GGUF/safetensors 权重，或在「插件包」安装智能移除模型包。',
                )}
              />
            </div>
          )}

          <div className="local-add-row" style={{ marginBottom: 6 }}>
            <button
              type="button"
              className="btn"
              data-testid="retouch-paint-toggle"
              aria-pressed={active}
              disabled={!canRetouch || busy}
              onClick={() => setRetouchActive(!active)}
            >
              {active ? tz('Exit brush', '退出涂抹') : tz('Paint to remove', '开始涂抹')}
            </button>
            <button
              type="button"
              className="btn primary"
              data-testid="retouch-apply"
              disabled={!canRetouch || busy || positiveStrokes === 0}
              onClick={() => { void applyRetouchDraft(); }}
            >
              {busy
                ? (draft.mode === 'smart' ? tz('Smart removing…', '智能消除中…') : tz('Fast removing…', '快速消除中…'))
                : (draft.mode === 'smart'
                    ? tz(`Apply Smart (${positiveStrokes})`, `应用智能消除 (${positiveStrokes})`)
                    : tz(`Apply Fast (${positiveStrokes})`, `应用快速消除 (${positiveStrokes})`))}
            </button>
          </div>

          {active && !noFilm && gateNoFilm && (
            <p className="caption" data-testid="retouch-nofilm-hint" style={{ marginBottom: 6 }}>
              {tz(
                'Film simulation is temporarily bypassed while retouching; exit brush to restore your film look.',
                '涂抹消除期间已自动暂时关闭胶片效果，退出涂抹后自动恢复胶片模拟。',
              )}
            </p>
          )}

          {busy && (
            <div className="local-add-row" data-testid="retouch-progress-row" style={{ marginBottom: 6, alignItems: 'center', gap: 6 }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="caption" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {progress?.stage || tz('Removing…', '正在移除…')} {progress ? `${Math.round(progress.fraction * 100)}%` : ''}
                </div>
                <div style={{ height: 4, background: 'var(--bg-subtle, rgba(255,255,255,0.12))', borderRadius: 2, overflow: 'hidden', marginTop: 2 }}>
                  <div style={{ width: `${Math.round((progress?.fraction ?? 0) * 100)}%`, height: '100%', background: 'var(--accent, #3b82f6)' }} />
                </div>
              </div>
              <button
                type="button"
                className="btn"
                data-testid="retouch-cancel"
                onClick={() => { void cancelRetouch(); }}
              >
                {tz('Cancel', '取消')}
              </button>
            </div>
          )}

          <div className="local-add-row" style={{ marginBottom: 6 }}>
            <button
              type="button"
              className="btn"
              data-testid="retouch-undo-stroke"
              disabled={busy || draft.strokes.length === 0}
              onClick={() => undoRetouchDraftStroke()}
            >
              {tz('Undo stroke', '撤销一笔')}
            </button>
            <button
              type="button"
              className="btn"
              data-testid="retouch-clear-draft"
              disabled={busy || draft.strokes.length === 0}
              onClick={() => clearRetouchDraft()}
            >
              {tz('Clear strokes', '清空草稿')}
            </button>
          </div>

          <ScrubSlider
            label={tz('Brush size', '笔刷大小')}
            value={draft.radius}
            range={[0.005, 0.2]}
            zero={0.03}
            snap={0.005}
            format={pct}
            disabled={busy}
            onChange={(v) => updateRetouchDraft({ radius: v })}
            testId="retouch-radius"
          />
          <ScrubSlider
            label={tz('Feather', '边缘羽化')}
            value={draft.feather}
            range={[0, 1]}
            zero={0.25}
            snap={0.05}
            format={pct}
            disabled={busy}
            onChange={(v) => updateRetouchDraft({ feather: v })}
            testId="retouch-feather"
          />
          <ToggleRow
            on={draft.erase}
            label={tz('Eraser (subtract stroke)', '橡皮擦（减去涂抹）')}
            disabled={busy}
            onChange={(on) => updateRetouchDraft({ erase: on })}
            testId="retouch-erase"
          />
          <ToggleRow
            on={draft.protectSubject}
            label={tz('Protect subject edges', '保护主体边缘')}
            disabled={busy}
            onChange={(on) => updateRetouchDraft({ protectSubject: on })}
            testId="retouch-protect-subject"
          />
          {!segInstalled && (
            <p className="caption">
              {tz('Install the subject model pack for smarter edge protection.', '安装主体分割模型包后可更好保护人物边缘。')}
            </p>
          )}

          {error && (
            <p className="caption" data-testid="retouch-error" style={{ color: '#f87171', marginTop: 4 }}>
              {error}
            </p>
          )}

          {ops.length > 0 && (
            <div className="local-list" data-testid="retouch-ops-list" style={{ marginTop: 6 }}>
              {ops.map((op, index) => (
                <div
                  key={op.id}
                  className={'local-chip' + (!op.enabled ? ' disabled' : '')}
                  data-testid={`retouch-op-${index}`}
                  onMouseEnter={() => setRetouchHighlight(op.id)}
                  onMouseLeave={() => setRetouchHighlight(null)}
                >
                  <button
                    type="button"
                    className="icon-btn"
                    data-testid={`retouch-op-toggle-${op.id}`}
                    title={op.enabled ? tz('Hide this removal', '暂时关闭对比') : tz('Enable this removal', '重新启用')}
                    disabled={busy}
                    onClick={() => { void toggleRetouchOp(op.id); }}
                    style={{ width: 20, height: 18 }}
                  >
                    {op.enabled ? '👁' : '○'}
                  </button>
                  <span className="local-chip-label">
                    {`#${index + 1} ${op.mode === 'smart' ? tz('Smart', '智能') : tz('Fast', '快速')} (${op.strokes.filter((s) => !s.erase).length})`}
                  </span>
                  {op.mode === 'smart' && (
                    <button
                      type="button"
                      className="icon-btn"
                      data-testid={`retouch-op-regen-${op.id}`}
                      title={tz('Try a different fill (new seed)', '换一个生成结果（新随机种子）')}
                      disabled={busy}
                      onClick={() => { void regenerateRetouchOp(op.id); }}
                      style={{ width: 20, height: 18 }}
                    >
                      ↻
                    </button>
                  )}
                  <span
                    className="local-chip-remove"
                    data-testid={`retouch-op-delete-${op.id}`}
                    title={tz('Delete', '删除')}
                    onClick={() => { if (!busy) void deleteRetouchOp(op.id); }}
                  >✕</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </Section>
  );
}
