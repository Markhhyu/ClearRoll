import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { legacyProcessVersions, sidecarProcessVersion } from '@shared/sidecar';
import { resolveCanvasSurround, resolveCanvasSurroundCss } from '@shared/theme';
import type { ReviewLights } from '../state/view';
import { useSettings } from '../state/settings';
import { jsonEqual } from '@shared/params';
import { openStyleReview } from '../app/photoWorkflow';
import { t } from '../i18n';
import { paintOutput } from '../image/colorSpace';
import { baseName } from '../platform';
import { readPreviewSnapshot } from '../state/editSnapshot';
import { libraryStore, useLibrary, visibleEntries } from '../state/library';
import { flowScope, flowStore, useFlow, endPhotoFlow, type PinnedPhoto } from '../state/photoFlow';
import { currentStyleBaseline, pinCurrentPhoto, sessionStore, useSession } from '../state/session';
import { inspectStyles, type StyleRow } from '../state/styleReview';
import { PrintStyleRow } from './PrintStyleRow';
import './photoFlow.css';

// Distinguish frames with identical names from different folders without
// showing complete source paths in the default layout.
function usePhotoLabel() {
  const roll = useFlow(s => s.roll);
  return useMemo(() => {
    const names = new Map<string, number>();
    for (const path of roll) {
      const key = baseName(path).toLowerCase();
      names.set(key, (names.get(key) ?? 0) + 1);
    }
    return (path: string) => {
      const name = baseName(path);
      return (names.get(name.toLowerCase()) ?? 0) > 1
        ? path.replaceAll('\\', '/').split('/').slice(-2).join('/') : name;
    };
  }, [roll]);
}

function useScope() {
  const frames = useSession(s => s.frames);
  const selection = useSession(s => s.selection);
  const picked = useSession(s => s.picked);
  const source = useFlow(s => s.source);
  const members = useFlow(s => s.members);
  const group = useFlow(s => s.group);
  const reviewed = useFlow(s => s.reviewed);
  const filter = useFlow(s => s.filter);
  const entries = useLibrary(s => s.catalog.entries);
  const visible = useLibrary(s => s.open ? visibleEntries(s) : null);
  const anchor = useLibrary(s => s.anchor);
  const selected = useLibrary(s => s.selection);
  return useMemo(() => flowScope({ frames, selection, picked }, visible ? {
    current: anchor && selected.includes(anchor) ? anchor : selected.at(-1) ?? null,
    visible: visible.map(entry => entry.path),
  } : undefined, { source, group, members, reviewed, filter }, entries),
  [frames, selection, picked, source, group, members, reviewed, filter, entries, visible, anchor, selected]);
}

function PreviewButton({ gallery = false }: { gallery?: boolean }) {
  const scope = useScope();
  const batch = useSession(s => s.batchExporting);
  const count = scope.targets.length;
  if (!count && scope.syncTargets.length) {
    return <button type="button" className="flow-preview-btn" disabled={batch} data-testid="flow-refresh-range"
      onClick={() => { flowStore.setState({ reviewed: scope.syncTargets }); openStyleReview(); }}>
      {t('flow.refresh', { count: scope.syncTargets.length })}
    </button>;
  }
  return (
    <button type="button" className="flow-preview-btn" data-testid={gallery ? 'library-flow-preview' : 'flow-preview'}
      disabled={batch || !count} onClick={openStyleReview}
      title={t('flow.previewHint', { hidden: scope.hiddenPicks.length })}>
      {t('flow.preview')} <b>{count}</b>
    </button>
  );
}

export function LibraryStylePreview() {
  const source = useFlow(s => s.source);
  return source && <PreviewButton gallery />;
}

function Picture({ photo }: { photo: PinnedPhoto }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    if (ref.current) paintOutput(ref.current, photo.image);
  }, [photo]);
  return <canvas ref={ref} role="img" aria-label={baseName(photo.path)} />;
}

function PinnedBar() {
  const label = usePhotoLabel();
  const source = useFlow(s => s.source);
  const reference = useFlow(s => s.reference);
  const comparing = useFlow(s => s.comparing);
  const current = useSession(s => s.selection);
  const ready = useSession(s => !!s.engineSession && s.badge === 'full' && !s.developing && !s.redecoding &&
    !s.batchExporting && !s.externalEditConflict && !s.pair && !s.softProof.enabled && s.tool === 'select');
  const [error, setError] = useState(false);

  function capture(isSource: boolean) {
    setError(!pinCurrentPhoto(isSource));
  }

  return (
    <div className="flow-bar" data-testid="flow-bar">
      <span className="flow-current" title={current ?? ''}>
        {t('flow.current')} <strong data-testid="flow-current-name">{current && label(current)}</strong>
      </span>
      <button type="button" data-testid="flow-pin" onClick={() => capture(true)} disabled={!ready}
        title={[t(ready ? 'flow.pinHint' : 'flow.wait'), source?.path].filter(Boolean).join('\n')} className={source ? 'flow-pinned' : ''}>
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5 2h6l-1 5 3 3H3l3-3-1-5ZM8 10v4" /></svg>
        {source ? t('flow.pinAgain') : t('flow.pin')}
        {source && <strong data-testid="flow-source-name">{label(source.path)}</strong>}
      </button>
      {source && <>
        <button type="button" data-testid="flow-reference" className="flow-reference-control" disabled={!ready} title={t('flow.referenceHint')}
          onClick={() => capture(false)} aria-label={t('flow.reference')}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1 2h11v9H1zM5 14h10V6M1 9l4-4 5 6" /></svg>
          <span>{t('flow.reference')}</span>
        </button>
        {reference && <button type="button" data-testid="flow-follow" className="flow-reference-control" onClick={() => flowStore.setState({ reference: null })}
          title={t('flow.followHint')} aria-label={t('flow.follow')}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 1 2 5l4 4M2 5h7a4.5 4.5 0 0 1 0 9H6" /></svg>
          <span>{t('flow.follow')}</span>
        </button>}
        <button type="button" data-testid="flow-compare" aria-pressed={comparing}
          title={t('flow.compareHint', { name: (reference ?? source).path })} aria-label={t('flow.compare')}
          onClick={() => flowStore.setState({ comparing: !comparing })}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 3h12v10H2zM8 2v12" /></svg>
          <span>{t('flow.compare')}</span>
        </button>
        <PreviewButton />
        <button type="button" className="flow-end" aria-label={t('flow.end')} title={t('flow.end')}
          data-testid="flow-end" onClick={() => endPhotoFlow()}>×</button>
      </>}
      {error && <button type="button" role="alert" className="flow-warning" onClick={() => setError(false)}>{t('flow.wait')} ×</button>}
    </div>
  );
}

export function PhotoTools() {
  const multiple = useSession(s => s.frames.length > 1);
  const pinned = useFlow(s => !!s.source);
  return (multiple || pinned) && <div className="flow-tools"><PinnedBar /></div>;
}

export function PhotoStage({ children, lights }: { children: ReactNode; lights: ReviewLights }) {
  // Match the editor's actual canvas surround, including review lights.
  // The panel theme can be light even when the canvas is dark grey.
  const theme = useSettings(s => s.theme);
  const surround = useSettings(s => s.canvasSurround);
  const channel = lights === 'dim' ? resolveCanvasSurround(theme, surround) * 0.25 * 255 : 0;
  const backgroundColor = lights === 'on' ? resolveCanvasSurroundCss(theme, surround)
    : `rgb(${channel} ${channel} ${channel})`;
  const label = usePhotoLabel();
  const photo = useFlow(s => s.comparing && (s.reference ?? s.source));
  const [held, setHeld] = useState(false);
  const scope = useScope();
  const reviewed = useFlow(s => s.reviewed);
  useLayoutEffect(() => {
    // A filter can shrink a reviewed set, never increase it. This applies
    // with the dialog closed, too. Only an explicit refresh opts back in.
    if (reviewed && !jsonEqual(scope.targets, reviewed)) flowStore.setState({ reviewed: scope.targets });
  }, [scope, reviewed]);

  return <>
    <div className="flow-stage" data-comparing={!!photo} data-held={held}>
      {photo && (
        <aside className="flow-reference" style={{ backgroundColor }} data-testid="flow-reference-pane">
          <Picture photo={photo} />
          <span title={photo.path}>{t('flow.readOnly')} · <strong>{label(photo.path)}</strong></span>
        </aside>
      )}
      {children}
      {photo && <button type="button" className="flow-hold" data-testid="flow-hold"
        onPointerDown={e => { e.currentTarget.setPointerCapture(e.pointerId); setHeld(true); }}
        onLostPointerCapture={() => setHeld(false)} onPointerCancel={() => setHeld(false)}
        onKeyDown={e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); setHeld(true); } }}
        onKeyUp={() => setHeld(false)} onBlur={() => setHeld(false)}>{t('flow.hold')}</button>}
    </div>
  </>;
}

function StyleRows({ paths, print }: { paths: readonly string[]; print: boolean }) {
  const label = usePhotoLabel();
  const source = useFlow(s => s.source);
  const path = useSession(s => s.selection);
  const recipe = useSession(s => s.sidecar);
  const conflict = useSession(s => s.externalEditConflict);
  const versions = useSession(s => s.hello?.process_versions ?? legacyProcessVersions);
  const catalog = useSession(s => s.catalog);
  const hello = useSession(s => s.hello);
  const request = useMemo(() => ({ source, paths, path, recipe, versions, conflict, print, catalog, hello }),
    [source, paths, path, recipe, versions, conflict, print, catalog, hello]);
  const [state, setState] = useState<{ request: typeof request; rows: StyleRow[] | null }>();
  useEffect(() => {
    if (!source || !paths.length || conflict) return;
    let active = true;
    const captured = flowStore.getState();
    const frames = sessionStore.getState().frames;
    const library = libraryStore.getState();
    function current() {
      const editor = sessionStore.getState();
      const flow = flowStore.getState();
      const now = libraryStore.getState();
      return active && flow.open && flow === captured && flow.source === source && editor.frames === frames &&
        editor.catalog === catalog && editor.hello === hello &&
        editor.selection === path && editor.sidecar === recipe && !editor.externalEditConflict && !editor.batchExporting &&
        now.open === library.open && now.catalog.entries === library.catalog.entries &&
        (!now.open || visibleEntries(now) === visibleEntries(library));
    }
    void inspectStyles(source, paths, versions, { path, recipe, baseline: currentStyleBaseline() },
      readPreviewSnapshot, current, print ? catalog : undefined)
      .catch(() => null).then(rows => { if (current()) setState({ request, rows }); });
    return () => { active = false; };
  }, [request, path, recipe, source, paths, versions, conflict, print, catalog, hello]);

  if (!paths.length) return <p role="status">{t('flow.noTargets')}</p>;
  if (conflict || (state?.request === request && !state.rows)) return <p role="alert">{t('flow.stale')}</p>;
  if (!state?.rows || state.request !== request) return <p role="status">{t('flow.loading')}</p>;
  return <ol className="flow-list">
    {state.rows.map(row => row.result === 'print' ?
      <PrintStyleRow key={row.path} comparison={row.comparison} catalog={catalog} label={label(row.path)} path={row.path} /> : (
      <li key={row.path} data-testid="flow-preview-row" data-path={row.path} data-result={row.result}>
        <strong title={row.path}>{label(row.path)}</strong>
        <span>{t(`flow.${row.result}` as const)}</span>
      </li>
    ))}
  </ol>;
}

export function StyleReviewDialog() {
  const label = usePhotoLabel();
  const source = useFlow(s => s.source);
  const open = useFlow(s => s.open);
  const scope = useScope();
  const [revision, refresh] = useState(0);
  const [print, selectPrint] = useState(false);
  useEffect(() => {
    if (!open || !print) return;
    // Recheck the existing review set on return. Only the explicit footer
    // action below may expand it to newly visible photos.
    const recheck = () => refresh(v => v + 1);
    window.addEventListener('focus', recheck);
    return () => window.removeEventListener('focus', recheck);
  }, [open, print]);
  if (!source || !open) return null;
  const doc = source.recipe.document;
  const variant = doc && doc.variants.find(v => v.id === doc.activeVariantId);
  return (
    <Dialog.Root open onOpenChange={value => { if (!value) flowStore.setState({ open: false }); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="flow-scrim" />
        <Dialog.Content className="flow-dialog" data-print={print} data-testid="flow-preview-dialog">
          <header>
            <Dialog.Title>{t('flow.title')}</Dialog.Title>
            <Dialog.Close className="flow-end" aria-label={t('flow.close')} data-testid="flow-preview-close">×</Dialog.Close>
          </header>
          <div className="flow-modes" role="group" aria-label={t('flow.preview')}>
            <button type="button" aria-pressed={!print} data-testid="flow-tone" onClick={() => selectPrint(false)}>
              {t('flow.tone')}
            </button>
            <button type="button" aria-pressed={print} data-testid="flow-print" onClick={() => selectPrint(true)}>
              {t('flow.print')}
            </button>
          </div>
          <Dialog.Description>{t(print ? 'flow.printAbout' : 'flow.description')}</Dialog.Description>
          <div className="flow-summary">
            <Picture photo={source} />
            <div>
              <strong title={source.path}>{t(source.draft ? 'flow.draft' : 'flow.source')} · {label(source.path)}</strong>
              <small>PV {sidecarProcessVersion(source.recipe)}{variant && ` · ${variant.name || variant.id}`}</small>
              <span data-testid="flow-preview-count">{t('flow.count', { count: scope.targets.length, hidden: scope.hiddenPicks.length })}</span>
            </div>
          </div>
          {!!scope.hiddenPicks.length && <details>
            <summary>{t('flow.hidden', { count: scope.hiddenPicks.length })}</summary>
            {scope.hiddenPicks.map(path => <span key={path} title={path}>{label(path)}</span>)}
          </details>}
          <StyleRows paths={scope.targets} print={print} key={revision} />
          <footer>
            <button className="btn" disabled={!scope.syncTargets.length} data-testid="flow-preview-refresh"
              onClick={() => { flowStore.setState({ reviewed: scope.syncTargets }); refresh(v => v + 1); }}>
              {t('flow.refresh', { count: scope.syncTargets.length })}
            </button>
            <Dialog.Close className="btn primary">{t('flow.done')}</Dialog.Close>
          </footer>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
