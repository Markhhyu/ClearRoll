// EditorWindow.tsx — three regions and a filmstrip (ARCHITECTURE §7.1):
// Film and Print (left) | top bar + canvas + filmstrip | Parameters (right).

import { Suspense, lazy, useRef } from 'react';
import { Canvas } from '../canvas/Canvas';
import { LeftRail } from '../panels/LeftRail';
import { RightRail } from '../panels/RightRail';
import { useSettings } from '../state/settings';
import { useSession } from '../state/session';
import { PhotoStage, PhotoTools, StyleReviewDialog } from './PhotoFlow';
import { Filmstrip } from './Filmstrip';
import { TopBar } from './TopBar';
import { HostFailure } from './HostFailureDialog';
import { StartupUpdateDialog } from './StartupUpdateDialog';
import { LibraryView, type LibraryPosition } from './LibraryView';
import { ExportPage } from '../export/ExportPage';
import { PanelResize } from '../controls/PanelResize';
import { ModuleBar } from './ModuleBar';
import { useLibrary } from '../state/library';

const SettingsDialog = lazy(() => import('./Dialogs').then((m) => ({ default: m.SettingsDialog })));
const AboutDialog = lazy(() => import('./Dialogs').then((m) => ({ default: m.AboutDialog })));
const ShortcutsDialog = lazy(() => import('./Dialogs').then((m) => ({ default: m.ShortcutsDialog })));
const HistoryDialog = lazy(() => import('./Dialogs').then((m) => ({ default: m.HistoryDialog })));

export function EditorWindow() {
  const left = useSettings((s) => s.leftCollapsed);
  const right = useSettings((s) => s.rightCollapsed);
  const strip = useSettings((s) => s.filmstripCollapsed);
  const batch = useSession((s) => s.batchExporting);
  const ready = useSession((s) => s.hostState.phase === 'ready');
  const exportOpen = useSession((s) => s.exportOpen);
  const reviewLights = useSession((s) => s.reviewLights);
  const settingsOpen = useSession((s) => s.settingsOpen);
  const aboutOpen = useSession((s) => s.aboutOpen);
  const shortcutsOpen = useSession((s) => s.shortcutsOpen);
  const historyOpen = useSession((s) => s.historyOpen);
  const dialogOpen = settingsOpen || aboutOpen || shortcutsOpen || historyOpen;
  const libraryPositionRef = useRef<LibraryPosition | null>(null);
  const libraryOpen = useLibrary((s) => s.open);
  const lights = libraryOpen || exportOpen || dialogOpen ? 'on' : reviewLights;
  return (
    <>
      <div className="editor-commands">
        <ModuleBar lights={lights}><PhotoTools /></ModuleBar>
        <ExportPage editorVisible={!libraryOpen && !dialogOpen} />
      </div>
      <div
        className="editor"
        style={{ ['--left-col' as string]: left ? '0px' : 'var(--left-width)', ['--right-col' as string]: right ? '0px' : 'var(--right-width)', pointerEvents: batch ? 'none' : undefined }}
        data-testid="editor"
        data-review-lights={lights}
      >
        {left ? <div /> : <LeftRail />}
        <main className="centre" style={{ position: 'relative' }}>
          {!left && <PanelResize side="left" />}
          {!right && <PanelResize side="right" />}
          <TopBar />
          <PhotoStage lights={lights}><Canvas lights={lights} /></PhotoStage>
          {!strip && <Filmstrip />}
          <HostFailure />
        </main>
        {right ? <div /> : <RightRail />}
      </div>
      <Suspense fallback={null}>
        {settingsOpen && <SettingsDialog />}
        {aboutOpen && <AboutDialog />}
        {shortcutsOpen && <ShortcutsDialog />}
        {historyOpen && <HistoryDialog />}
      </Suspense>
      {libraryOpen && <LibraryView positionRef={libraryPositionRef} />}
      <StyleReviewDialog />
      <StartupUpdateDialog blocked={!ready || dialogOpen || exportOpen || batch} />
    </>
  );
}
