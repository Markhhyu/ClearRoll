import { useRef } from 'react';
import type { GroupReview } from '@shared/groupReview';
import messages from '../../../assets/i18n/groupReview.json';
import { localizedName as label, t } from '../i18n';
import { libraryStore, useLibrary } from '../state/library';
import { flowStore, stripReview, useFlow, visibleStrip } from '../state/photoFlow';
import { click, getNavigationTrace, sessionStore, useSession, type SessionState } from '../state/session';
import './groupReview.css';

function blocked(s: SessionState) {
  return s.batchExporting || s.exportOpen || s.settingsOpen || s.aboutOpen || s.shortcutsOpen || s.historyOpen ||
    s.developing || s.redecoding || s.retouchBusy || s.subjectDetecting || s.externalEditConflict || s.tool !== 'select';
}

function ready(s: SessionState) {
  return !!s.engineSession && s.badge === 'full' && !s.nativeSizePending && !s.lastError && !s.stalePacks.length;
}

export function ReviewedBadge() {
  return <span className="reviewed-badge" title={label(messages.reviewed)} aria-label={label(messages.reviewed)} role="img">
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M1 8q7-10 14 0-7 10-14 0Z" />
      <circle cx="8" cy="8" r="2" />
    </svg>
  </span>;
}

export function ReviewControls({ progress }: { progress: GroupReview }) {
  const selection = useSession(s => s.selection);
  const flow = useFlow(s => s);
  const locked = useSession(blocked);
  const inLibrary = useLibrary(s => s.open);
  const canMark = useSession(ready);
  const disabled = locked || inLibrary || flow.open;
  const { current, done, total, hiddenPending, next } = progress;
  const marked = !!current && done.includes(current);
  const markLabel = label(marked ? messages.reopen : messages.mark);
  const pressed = useRef<GroupReview | null>(null);

  function perform(action: 'toggle' | 'next') {
    // A different photo can finish opening between pointer-down and click.
    const start = pressed.current;
    pressed.current = null;
    if (start && start !== progress) return;
    // Navigation can start before React has replaced the old frame. Recheck
    // the actual lock, filter and destination at the moment of the gesture.
    const editor = sessionStore.getState(), library = libraryStore.getState();
    if (blocked(editor) || library.open || flow.open || flow !== flowStore.getState() ||
        editor.selection !== selection || getNavigationTrace().pending !== null) return;
    const paths = visibleStrip(editor.frames, flow.filter, library.catalog.entries);
    const latest = stripReview(selection, paths, flow);
    if (!latest || latest.current !== current) return;
    if (action === 'next') {
      if (next && next === latest.next && paths.includes(next)) click(next);
      return;
    }
    if (!current || current !== selection || !ready(editor)) return;
    const reviewDone = new Set(flow.reviewDone);
    if (marked) reviewDone.delete(current);
    else reviewDone.add(current);
    flowStore.setState({ reviewDone });
  }

  return <section className="group-review" data-testid="group-review" aria-label={label(messages.progress)}
    title={label(messages.note)} onPointerDown={() => { pressed.current = progress; }}
    onPointerCancel={() => { pressed.current = null; }} onKeyDown={e => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      e.stopPropagation();
      if (e.repeat) e.preventDefault();
      else pressed.current = progress;
    }}>
    <div role="status" className="group-review-count" data-testid="group-review-count">
      <span>{label(messages.reviewed)}</span> <b>{done.length}/{total}</b>
    </div>
    <progress aria-label={label(messages.progress)} max={total} value={done.length} />
    {!!hiddenPending.length && <div className="group-review-hidden" data-testid="group-review-hidden"
      title={label(messages.filtered)}>{label(messages.hidden)} <b>{hiddenPending.length}</b></div>}
    <button type="button" data-testid="group-review-mark" disabled={disabled || !current || !canMark}
      title={!current ? label(messages.outside) : !canMark ? t('flow.wait') : label(messages.note)}
      data-reviewed={marked} onClick={() => perform('toggle')}>{markLabel}</button>
    <button type="button" data-testid="group-review-next" disabled={disabled || !next}
      title={!next && hiddenPending.length ? label(messages.filtered) : label(messages.next)}
      onClick={() => perform('next')}>{label(messages.next)}</button>
  </section>;
}
