// ModuleBar.tsx — the three top-level modules of the window.
//
// The Library, the Develop editor and the Export page used to be separate
// layers (two fixed overlays and the editor underneath), so moving between
// them meant hunting for icons in the canvas bar. This strip gives the window
// one order — Library | Develop | Export — that stays visible in all three.

import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import type { CSSProperties, ReactNode } from 'react';
import { t, type StringKey } from '../i18n';
import { SidebarLeft, SidebarRight } from '../controls/icons';
import { CANVAS_SURROUND_LIST, DEFAULT_CANVAS_SURROUND, THEME_LIST, THEMES } from '@shared/theme';
import { settingsStore, useSettings } from '../state/settings';
import { sessionStore, setPages, useSession } from '../state/session';
import type { ReviewLights } from '../state/view';
import { libraryStore, openSelection, setLibraryOpen, useLibrary } from '../state/library';

type Module = 'library' | 'develop' | 'export';

const MODULES: { id: Module; label: StringKey; hint: StringKey }[] = [
  { id: 'library', label: 'topBar.library', hint: 'moduleBar.browseAndCullImportedPhotographsCtrlShift' },
  { id: 'develop', label: 'history.edit', hint: 'moduleBar.editTheSelectedPhotograph' },
  { id: 'export', label: 'helpExport', hint: 'moduleBar.renderTheSelectedPhotographsToFilesCtrl' },
];

/** The currently visible module, derived from the existing page flags. */
export function currentModule(): Module {
  const state = sessionStore.getState();
  if (state.exportOpen) return 'export';
  if (libraryStore.getState().open) return 'library';
  return 'develop';
}

/** Switch modules without losing the selection. */
export function showModule(module: Module): void {
  if (sessionStore.getState().batchExporting) return;
  if (module === 'develop' && currentModule() === 'develop') return;
  const library = libraryStore.getState();
  if (library.open && library.selection?.length && module !== 'library') {
    const focus = library.selection.includes(library.anchor ?? '') ? library.anchor! : library.selection[library.selection.length - 1]!;
    void openSelection(undefined, focus).then(() => {
      if (module === 'export' && sessionStore.getState().selection === focus) setPages({ exportOpen: true });
    });
    return;
  }
  if (module === 'library') {
    setPages({ exportOpen: false });
    const editor = sessionStore.getState();
    if (!library.open && editor.selection && library.catalog?.entries.some((entry) => !entry.sample && entry.path === editor.selection)) {
      const registered = new Set(library.catalog.entries.filter(entry => !entry.sample).map((entry) => entry.path));
      libraryStore.setState({ rangeOrigin: null, selection: editor.picked.filter((path) => registered.has(path)), anchor: editor.selection });
    }
    setLibraryOpen(true);
  } else if (module === 'develop') {
    setLibraryOpen(false);
    setPages({ exportOpen: false });
  } else {
    setLibraryOpen(false);
    setPages({ exportOpen: true });
  }
}

function LibraryPanelToggles() {
  const navigation = useSettings((s) => !s.libraryNavigationCollapsed);
  const info = useSettings((s) => !s.libraryInfoCollapsed);
  const navigationLabel = t(navigation ? 'libraryView.hideNavigation' : 'libraryView.showNavigation');
  const infoLabel = t(info ? 'libraryView.hidePhotoInfo' : 'libraryView.showPhotoInfo');
  return (
    <div className="library-panel-toggles">
      <button type="button" className="icon-btn" data-testid="library-toggle-navigation"
        aria-expanded={navigation} aria-controls="library-navigation" aria-label={navigationLabel} title={navigationLabel}
        onClick={() => settingsStore.getState().set('libraryNavigationCollapsed', navigation)}>
        <SidebarLeft aria-hidden="true" />
      </button>
      <button type="button" className="icon-btn" data-testid="library-toggle-info"
        aria-expanded={info} aria-controls="library-info" aria-label={infoLabel} title={infoLabel}
        onClick={() => settingsStore.getState().set('libraryInfoCollapsed', info)}>
        <SidebarRight aria-hidden="true" />
      </button>
    </div>
  );
}

export function ModuleBar({ lights = 'on', children }: { lights?: ReviewLights; children?: ReactNode } = {}) {
  const active = useSession((s) => (s.exportOpen ? 'export' : null));
  const libraryOpen = useLibrary((s) => s.open);
  const selection = useSession((s) => s.selection);
  const module: Module = active === 'export' ? 'export' : libraryOpen ? 'library' : 'develop';
  const pickedInLibrary = useLibrary((s) => s.selection?.length ?? 0);
  const busy = useSession((s) => s.batchExporting);
  const theme = useSettings((s) => s.theme);
  const canvasSurround = useSettings((s) => s.canvasSurround ?? DEFAULT_CANVAS_SURROUND);
  const activeTheme = THEMES[theme];
  const canExport = libraryOpen ? pickedInLibrary > 0 || !!selection : !!selection;
  return (
    <nav className="module-bar" data-testid="module-bar" data-review-lights={lights} aria-label={t('moduleBar.modules')}>
      <span className="module-bar-title">{t('moduleBar.clearroll')}</span>
      <div className="module-bar-tabs">
        {MODULES.map((m) => (
          <button
            key={m.id}
            type="button"
            className={'module-tab' + (module === m.id ? ' is-active' : '')}
            aria-current={module === m.id ? 'page' : undefined}
            title={t(m.hint)}
            disabled={busy || (m.id === 'export' && !canExport)}
            onClick={() => showModule(m.id)}
            data-testid={'module-' + m.id}
          >
            {t(m.label)}
          </button>
        ))}
      </div>
      <span className="module-bar-sep" aria-hidden="true" />
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button
            type="button"
            className="theme-switcher"
            title={t('moduleBar.switchColourTheme')}
            aria-label={t('moduleBar.switchColourTheme')}
            data-testid="theme-switcher"
          >
            <span
              className="theme-swatch"
              style={{ background: activeTheme.swatch, '--swatch-accent': activeTheme.accent } as CSSProperties}
              aria-hidden="true"
            />
            <span>{t(activeTheme.label)}</span>
            <span className="theme-caret" aria-hidden="true">▾</span>
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="menu" sideOffset={6} align="start" data-testid="theme-menu">
            {THEME_LIST.map((item) => (
              <DropdownMenu.Item
                key={item.id}
                className="menu-item theme-menu-item"
                data-testid={`theme-option-${item.id}`}
                onSelect={() => settingsStore.getState().set('theme', item.id)}
              >
                <span
                  className="theme-swatch"
                  style={{ background: item.swatch, '--swatch-accent': item.accent } as CSSProperties}
                  aria-hidden="true"
                />
                <span>{t(item.label)}</span>
                {theme === item.id && <span className="theme-menu-check" aria-hidden="true">✓</span>}
              </DropdownMenu.Item>
            ))}
            <DropdownMenu.Separator className="menu-sep" />
            <DropdownMenu.Label className="menu-label">{t('dialogs.canvasSurround')}</DropdownMenu.Label>
            {CANVAS_SURROUND_LIST.map((item) => (
              <DropdownMenu.Item
                key={item.id}
                className="menu-item theme-menu-item"
                data-testid={`canvas-surround-option-${item.id}`}
                onSelect={() => settingsStore.getState().set('canvasSurround', item.id)}
              >
                <span
                  className="theme-swatch"
                  style={{ background: item.swatch } as CSSProperties}
                  aria-hidden="true"
                />
                <span>{t(item.label)}</span>
                {canvasSurround === item.id && <span className="theme-menu-check" aria-hidden="true">✓</span>}
              </DropdownMenu.Item>
            ))}
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      {module === 'library' && <LibraryPanelToggles />}
      {module === 'develop' && children}
    </nav>
  );
}
