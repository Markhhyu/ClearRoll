// RetouchSection.tsx — RightRail panel for non-destructive pre-film object removal.
// Workflow: paint multiple strokes across target objects, then click Apply.

import { useEffect } from 'react';
import { isSampledRetouch, type RetouchMode, type RetouchOp } from '@shared/retouch';
import { ScrubSlider, Section, ToggleRow, useSectionState } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { type StringKey, useI18n } from '../i18n';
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
const MODE_OPTIONS: { mode: RetouchMode; label: StringKey; help?: StringKey }[] = [
  { mode: 'fast', label: 'retouchOverlay.fastErase' },
  { mode: 'smart', label: 'retouchOverlay.smartErase', help: 'retouchSection.generativeComplexRemovalCrowdsShadows' },
  { mode: 'clone', label: 'retouchOverlay.cloneBrush' },
  { mode: 'heal', label: 'retouchOverlay.healBrush' },
];

export function RetouchSection() {
  const { t } = useI18n();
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
  const { collapsed } = useSectionState('retouch');
  useEffect(() => () => { setRetouchActive(false); }, [collapsed, canRetouch]);
  const smartReady = smartInstalled || Boolean(aiSmartModelPath.trim()) || Boolean(hello?.ai_runtime?.smart_worker_configured);

  const sampled = isSampledRetouch(draft.mode);
  const positiveStrokes = draft.strokes.filter((s) => !s.erase).length;
  const pct = (v: number) => `${Math.round(v * 100)}%`;

  return (
    <Section
      id="retouch"
      title={t('retouchSection.objectRemovalRetouch')}
      help={t('retouchSection.preFilmRetouchHelp')}
      trailing={ops.length > 0 ? String(ops.filter((o) => o.enabled).length) : undefined}
      onReset={() => { void clearAllRetouchOps(); }}
      resetHelp={t('retouchSection.removeAllRetouchEdits')}
      resetEnabled={ops.length > 0 && !busy}
    >
      {pair ? (
        <p className="caption" data-testid="retouch-pair-hint">
          {t('retouchSection.objectRemovalIsAvailableForSinglePhotos')}
        </p>
      ) : (
        <>
          <div className="segmented" role="tablist" style={{ padding: '0 0 6px', flexWrap: 'wrap' }}>
            {MODE_OPTIONS.map(({ mode, label, help }) => {
              const selected = draft.mode === mode;
              return (
                <button
                  key={mode}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  className={selected ? 'on' : ''}
                  data-testid={'retouch-mode-' + mode}
                  disabled={busy || (!selected && draft.strokes.length > 0 && (sampled || isSampledRetouch(mode)))}
                  title={help ? t(help) : undefined}
                  onClick={() => updateRetouchDraft({
                    mode,
                    ...(!isSampledRetouch(mode) ? { pickSource: false, spotPreview: false } : {}),
                  })}
                >
                  {t(label)}
                </button>
              );
            })}
          </div>

          {sampled && (
            <button
              type="button"
              className="btn"
              style={{ marginBottom: 6 }}
              data-testid="retouch-pick-source"
              aria-pressed={active && (draft.pickSource || !draft.source)}
              disabled={!canRetouch || busy || draft.strokes.length > 0}
              onClick={() => {
                setRetouchActive(true);
                updateRetouchDraft({ pickSource: true });
              }}
            >
              {t(draft.source ? 'retouchSection.changeSource' : 'retouchSection.pickSource')}
            </button>
          )}

          {sampled && (
            <ToggleRow
              on={active && !!draft.spotPreview}
              label={t('retouchSection.spotPreview')}
              disabled={!canRetouch || busy}
              onChange={(on) => {
                if (on) setRetouchActive(true);
                updateRetouchDraft({ spotPreview: on });
              }}
              testId="retouch-spot-preview"
            />
          )}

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
                {t('retouchSection.installRemovalModel')}
              </button>
              <HelpTip
                text={t('retouchSection.bigLamaFp16100MbRunsLocally')}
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
                {t('retouchSection.configureSmartEngine')}
              </button>
              <HelpTip
                text={t('retouchSection.installAnInpaintSmartGgufModelPack')}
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
              {active ? t('retouchSection.exitBrush')
                : t(sampled ? 'retouchSection.paintTarget' : 'retouchSection.paintToRemove')}
            </button>
            <button
              type="button"
              className="btn primary"
              data-testid="retouch-apply"
              disabled={!canRetouch || busy || positiveStrokes === 0 || (sampled && !draft.source)}
              onClick={() => { void applyRetouchDraft(); }}
            >
              {sampled
                ? (busy ? t('retouch.applyingSampledBrush') : t('retouchSection.applySampled', { positiveStrokes }))
                : busy
                  ? (draft.mode === 'smart' ? t('retouchSection.smartRemoving') : t('retouchSection.fastRemoving'))
                  : t(draft.mode === 'smart' ? 'retouchSection.applySmart' : 'retouchSection.applyFast', { positiveStrokes })}
            </button>
          </div>

          {active && !noFilm && gateNoFilm && (
            <p className="caption" data-testid="retouch-nofilm-hint" style={{ marginBottom: 6 }}>
              {t('retouchSection.filmSimulationIsTemporarilyBypassedWhileRetouching')}
            </p>
          )}

          {busy && (
            <div className="local-add-row" data-testid="retouch-progress-row" style={{ marginBottom: 6, alignItems: 'center', gap: 6 }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="caption" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {progress?.stage || t('retouchSection.removing')} {progress ? `${Math.round(progress.fraction * 100)}%` : ''}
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
                {t('canvas.cancel')}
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
              {t('retouchSection.undoStroke')}
            </button>
            <button
              type="button"
              className="btn"
              data-testid="retouch-clear-draft"
              disabled={busy || draft.strokes.length === 0}
              onClick={() => clearRetouchDraft()}
            >
              {t('retouchSection.clearStrokes')}
            </button>
          </div>

          <ScrubSlider
            label={t('retouchSection.brushSize')}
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
            label={t('retouchSection.feather')}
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
            label={t('retouchSection.eraserSubtractStroke')}
            disabled={busy}
            onChange={(on) => updateRetouchDraft({ erase: on })}
            testId="retouch-erase"
          />
          <ToggleRow
            on={draft.protectSubject}
            label={t('retouchSection.protectSubjectEdges')}
            disabled={busy}
            onChange={(on) => updateRetouchDraft({ protectSubject: on })}
            testId="retouch-protect-subject"
          />
          {!segInstalled && (!sampled || draft.protectSubject) && (
            <p className="caption">
              {t('retouchSection.installTheSubjectModelPackForSmarter')}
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
                    title={op.enabled ? t('retouchSection.hideThisRemoval') : t('retouchSection.enableThisRemoval')}
                    disabled={busy}
                    onClick={() => { void toggleRetouchOp(op.id); }}
                    style={{ width: 20, height: 18 }}
                  >
                    {op.enabled ? '👁' : '○'}
                  </button>
                  <span className="local-chip-label">
                    {`#${index + 1} ${t(op.mode === 'clone' ? 'retouchOverlay.cloneBrush'
                      : op.mode === 'heal' ? 'retouchOverlay.healBrush'
                        : op.mode === 'smart' ? 'retouchSection.smart' : 'retouchSection.fast')} (${op.strokes.filter((s) => !s.erase).length})`}
                  </span>
                  {op.mode === 'smart' && (
                    <button
                      type="button"
                      className="icon-btn"
                      data-testid={`retouch-op-regen-${op.id}`}
                      title={t('retouchSection.tryADifferentFillNewSeed')}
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
                    title={t('presetSection.delete')}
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
