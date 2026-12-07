// Modal page flags and their preview-scheduling boundary. Keep the editor's
// export/pair guard with the transition, not in any one calling button.

import { tz } from '../i18n';
import type { ClipboardState } from './clipboard';

export interface PagesState {
  exportOpen: boolean;
  settingsOpen: boolean;
  packsAutoCheck: boolean;
  aboutOpen: boolean;
  /** The `?` shortcut reference page. */
  shortcutsOpen: boolean;
  /** The Ctrl+H list of all undo steps for the current frame. */
  historyOpen: boolean;
  batchExporting: boolean;
}

export const PAGES_INITIAL: PagesState = {
  exportOpen: false,
  settingsOpen: false,
  packsAutoCheck: false,
  aboutOpen: false,
  shortcutsOpen: false,
  historyOpen: false,
  batchExporting: false,
};

/** Preserve the session command that also toggles copy-dialog groups. */
export type PagePatch = Partial<PagesState & Pick<ClipboardState, 'clipboardGroups'>>;

interface PageActionsDeps {
  get(): PagesState;
  set(patch: PagePatch & { status?: string }): void;
  pairComplete(): boolean;
  foregroundWork(): void;
  resumePreviewsWhenIdle(): void;
}

export function applyPagePatch(patch: PagePatch, deps: PageActionsDeps): void {
  if (patch.exportOpen && !deps.pairComplete()) {
    deps.set({ status: tz('Fill both frames before exporting this pair.', '请先在两格中都放入照片，再导出拼接。') });
    return;
  }
  deps.set(patch);
  const { batchExporting, exportOpen } = deps.get();
  if (batchExporting || exportOpen) deps.foregroundWork();
  else deps.resumePreviewsWhenIdle();
}
