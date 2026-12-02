// tauriSettings.ts - the SettingsPort adapter over Tauri's invoke and dialog.

import { invoke } from '@tauri-apps/api/core';
import { message } from '@tauri-apps/plugin-dialog';
import { inTauri } from '../../host/transport';
import type { SettingsPort } from '../../ports/settings';

export function createTauriSettingsPort(): SettingsPort {
  return {
    async setAgentRendering(preferences) {
      if (!inTauri()) return;
      await invoke('agent_rendering_set', { preferences });
    },
    async showError(text) {
      if (!inTauri()) { console.error(text); return; }
      await message(text, { title: 'SpektraLab', kind: 'error' });
    },
  };
}