// settings.ts - the shell services settings needs: the shared rendering
// preferences the command-line tools read, and an error dialog.
//
// `state/settings.ts` used to import @tauri-apps/api/core and
// @tauri-apps/plugin-dialog directly; off desktop both are no-ops.

import type { RenderPreferences } from '@shared/renderPreferences';

export interface SettingsPort {
  setAgentRendering(preferences: RenderPreferences): Promise<void>;
  showError(text: string): Promise<void>;
}

const disabled: SettingsPort = {
  setAgentRendering: async () => {},
  showError: async () => {},
};

let installed: SettingsPort | null = null;

export function installSettingsPort(port: SettingsPort): void {
  installed = port;
}

export function settingsPort(): SettingsPort {
  return installed ?? disabled;
}