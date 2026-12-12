// LensPicker.tsx — one searchable line for the manual lens/camera pick (WP-3I §6.2).
//
// The Lensfun database ships with the host, not with the app, so there is no
// complete list to scroll: the rows are the candidates this frame and this
// session already know (its own EXIF names, the profile the host matched, the
// picks made before). Typing filters them; Enter or a click picks a row, and
// typing a name that matches no row picks the typed name itself, because the
// host matches Lensfun names exactly.

import { useId, useState } from 'react';
import { t } from '../../../i18n';
import { matchesLensQuery } from '../../../state/lens';

export interface PickerRow {
  value: string;
  label: string;
  detail?: string;
  selected?: boolean;
}

export function LensPicker(p: {
  label: string;
  /** `data-testid` of the input itself: the stable hook for the test bridge. */
  testId: string;
  rows: PickerRow[];
  current: string | null;
  currentLabel?: string;
  onPick: (value: string) => void;
  onClear: () => void;
  disabled?: boolean;
  reason?: string;
}) {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const listId = useId();
  const visible = p.rows.filter((row) => matchesLensQuery(`${row.label} ${row.detail ?? ''}`, query));
  const commit = (value: string) => {
    const next = value.trim();
    if (!next) return;
    p.onPick(next);
    setQuery('');
    setOpen(false);
  };
  const expanded = open && !p.disabled && visible.length > 0;
  return (
    <div className="stock-picker" data-testid={`${p.testId}-field`} title={p.disabled ? p.reason : undefined}>
      <div className="row" style={{ gap: 4, alignItems: 'center' }}>
        <span className="row-label">{p.label}</span>
        <input
          className="stock-search"
          type="search"
          value={query}
          disabled={p.disabled}
          placeholder={t('negativeTab.searchLensProfiles')}
          aria-label={p.label}
          role="combobox"
          aria-expanded={expanded}
          aria-controls={listId}
          aria-autocomplete="list"
          data-testid={p.testId}
          onFocus={() => setOpen(true)}
          // A row keeps the focus on `mousedown`, so this only closes the list when the
          // user really moved on; Escape and a pick also close it.
          onBlur={() => setOpen(false)}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              commit(visible[0]?.value ?? query);
            } else if (e.key === 'Escape') {
              setQuery('');
              setOpen(false);
            }
          }}
        />
      </div>
      {p.current !== null && (
        <div className="stock-recent">
          <span className="stock-recent-label">{p.currentLabel ?? t('negativeTab.manual')}</span>
          <button
            type="button"
            className="stock-chip selected"
            title={t('negativeTab.useAutomaticLensMatching')}
            aria-label={t('negativeTab.useAutomaticLensMatching')}
            data-testid={`${p.testId}-clear`}
            onClick={p.onClear}
          >
            {p.current} ✕
          </button>
        </div>
      )}
      {expanded && (
        <div role="listbox" id={listId} aria-label={p.label} className="stock-list"
          style={{ maxHeight: 'calc(96px * var(--ui-scale))', overflowY: 'auto' }} data-testid={`${p.testId}-options`}>
          {visible.map((row) => (
            <div
              key={row.value}
              role="option"
              aria-selected={row.selected === true}
              className={'stock-row' + (row.selected ? ' selected' : '')}
              // Keep the input focused so the click below still lands after a blur-close.
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => commit(row.value)}
              data-value={row.value}
            >
              <span className="name">{row.label}</span>
              {row.detail && <span className="caption">{row.detail}</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
