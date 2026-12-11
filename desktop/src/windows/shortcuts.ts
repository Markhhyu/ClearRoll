// shortcuts.ts — the keyboard reference shown by ShortcutsDialog. The table in
// keys.ts is the source of truth for behaviour; this is the readable copy, so
// a test keeps the two from drifting apart.

import type { StringKey } from '@shared/translationKeys';

export interface ShortcutItem {
  /** The Windows chord, as written in the dialog. */
  keys: string;
  label: StringKey;
}

export interface ShortcutGroup {
  label: StringKey;
  items: ShortcutItem[];
}

export const SHORTCUT_GROUPS: ShortcutGroup[] = [
  {
    label: 'shortcuts.file',
    items: [
      { keys: 'Ctrl+O', label: 'exportPage.openFolder' },
      { keys: 'Ctrl+Shift+O', label: 'actions.openPhotographs' },
      { keys: 'Ctrl+Shift+L', label: 'topBar.library' },
      { keys: 'Ctrl+E', label: 'helpExport' },
      { keys: 'Ctrl+,', label: 'dialogs.settings' },
      { keys: 'Ctrl+Q', label: 'menus.quit' },
    ],
  },
  {
    label: 'history.edit',
    items: [
      { keys: 'Ctrl+Z', label: 'menus.undo' },
      { keys: 'Ctrl+Shift+Z', label: 'menus.redo' },
      { keys: 'Ctrl+H', label: 'dialogs.history' },
      { keys: 'Ctrl+Shift+C', label: 'shortcuts.copySettings' },
      { keys: 'Ctrl+Shift+V', label: 'shortcuts.pasteSettings' },
      { keys: 'Ctrl+A', label: 'shortcuts.selectAllPhotographs' },
      { keys: 'Ctrl+Shift+B', label: 'shortcuts.toggleTheAdjustmentLayer' },
    ],
  },
  {
    label: 'edgeView',
    items: [
      { keys: 'Ctrl+=', label: 'helpZoomIn' },
      { keys: 'Ctrl+-', label: 'helpZoomOut' },
      { keys: ', / Ctrl+0', label: 'shortcuts.fitToWindow' },
      { keys: '.', label: 'shortcuts.zoom100' },
      { keys: 'Y', label: 'shortcuts.beforeAfter' },
      { keys: 'L', label: 'shortcuts.cycleLightsOut' },
      { keys: 'J', label: 'shortcuts.toggleClippingWarnings' },
      { keys: 'O', label: 'shortcuts.toggleTheSelectedMaskOverlay' },
      { keys: 'Space (hold)', label: 'shortcuts.showTheDecodedOriginal' },
      { keys: 'F11', label: 'shortcuts.fullScreen' },
      { keys: 'Ctrl+B', label: 'shortcuts.toggleBothPanels' },
      { keys: 'Ctrl+Shift+F', label: 'shortcuts.toggleFilmstrip' },
    ],
  },
  {
    label: 'shortcuts.photographs',
    items: [
      { keys: '← / →', label: 'shortcuts.previousNext' },
      { keys: 'Delete', label: 'filmstrip.removeFromTheRoll' },
      { keys: '0 – 5 / P / X / U', label: 'shortcuts.rateFlagOrUnflagSelectedFrames' },
      { keys: 'Ctrl+J', label: 'shortcuts.newPhotoPair' },
      { keys: 'Ctrl+Alt+[ / ]', label: 'shortcuts.rotateLeftRight' },
    ],
  },
  {
    label: 'setAgentsTools',
    items: [
      { keys: 'V', label: 'helpSelect' },
      { keys: 'H', label: 'shortcuts.hand' },
      { keys: 'C', label: 'sectionCrop' },
      { keys: '[ / ]', label: 'shortcuts.decreaseIncreaseBrushSize' },
      { keys: 'Esc', label: 'shortcuts.leaveTheToolCloseAPage' },
    ],
  },
  {
    label: 'topBar.library',
    items: [
      { keys: '0 – 5', label: 'shortcuts.starRating' },
      { keys: 'P / X / U', label: 'shortcuts.pickRejectUnflag' },
      { keys: '← / →', label: 'shortcuts.moveTheSelection' },
      { keys: 'E', label: 'shortcuts.toggleLoupePreview' },
      { keys: 'C', label: 'shortcuts.compareTwoSelectedPhotographs' },
      { keys: 'N', label: 'shortcuts.surveySelectedPhotographs' },
      { keys: 'Ctrl+A', label: 'shortcuts.selectAllShown' },
      { keys: 'Enter / double-click', label: 'shortcuts.openInDevelop' },
      { keys: 'Delete', label: 'shortcuts.removeFromTheCatalog' },
      { keys: 'Esc', label: 'shortcuts.clearTheSelectionBack' },
    ],
  },
];
