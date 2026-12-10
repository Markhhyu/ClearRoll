import type { HelloResult, HostState } from '@shared/protocol';
import { featureGate } from '@shared/params';
import { tz } from '../i18n';
import { platform } from '../platform';
import { hostPort } from '../ports/host';
import { settingsStore } from './settings';
import type { SessionState } from './session';

type HostLifecycleState = Pick<SessionState,
  'hostState' | 'hello' | 'unsupported' | 'gate' | 'retouchBusy' | 'retouchProgress' |
  'retouchActiveProgressId' | 'subjectDetecting' | 'engineSession' | 'redecoding' | 'status'>;

interface HostLifecycleDependencies {
  get(): HostLifecycleState;
  set(patch: Partial<HostLifecycleState>): void;
  foregroundWork(): void;
  clearSubjectCache(): void;
  queueImportPreviews(): void;
  resumePreviewsWhenIdle(): void;
  reopenSelection(): void;
  invalidateRedecode(): void;
  resetSentParams(): void;
}

export function createHostLifecycle({
  get, set, foregroundWork, clearSubjectCache, queueImportPreviews, resumePreviewsWhenIdle,
  reopenSelection, invalidateRedecode, resetSentParams,
}: HostLifecycleDependencies) {
  let lastReadyHello: HelloResult | null = null;

  function takeHostState(st: HostState) {
    if (st.phase !== 'ready' || st.hello.backend?.available === false) foregroundWork();
    // The host answers but its engine could not start (no Vulkan device): the
    // files still list and thumbnail, nothing develops. Shown as a failure with
    // the host's own words.
    if (st.phase === 'ready' && st.hello.backend?.available === false) {
      clearSubjectCache();
      set({
        hello: st.hello,
        retouchBusy: false,
        retouchProgress: null,
        retouchActiveProgressId: null,
        subjectDetecting: false,
        hostState: { phase: 'failed', reason: st.hello.backend.error || tz('The engine has no GPU device to render on.', '引擎没有可用于渲染的 GPU 设备。'), detail: st.hello.build_info },
      });
      return;
    }
    set({ hostState: st });
    if (st.phase === 'ready') {
      const unsupported = (st.hello.capabilities?.backend?.unsupported_features as string[] | undefined) ?? [];
      set({
        hello: st.hello,
        unsupported,
        gate: featureGate(unsupported, settingsStore.getState().diBlueCompensation, st.hello.view_options?.includes('no_film') ?? false),
      });
      queueImportPreviews();
      resumePreviewsWhenIdle();
      // A new host (first start or a restart): re-open the frame from its sidecar.
      if (lastReadyHello !== st.hello) {
        lastReadyHello = st.hello;
        void syncAiRuntimeFromSettings();
        reopenSelection();
      }
    } else if (st.phase === 'restarting' || st.phase === 'failed') {
      invalidateRedecode();
      clearSubjectCache();
      set({
        engineSession: null,
        redecoding: false,
        subjectDetecting: false,
        retouchBusy: false,
        retouchProgress: null,
        retouchActiveProgressId: null,
        status: st.phase === 'failed' ? st.reason : tz('Restarting the engine…', '正在重启引擎…'),
      });
      resetSentParams();
    }
  }

  async function connect() {
    let stateEvents = 0;
    hostPort().onState((st) => {
      stateEvents++;
      takeHostState(st);
    });
    try {
      const initial = await hostPort().state();
      // Events delivered while this request was in flight are newer than its
      // snapshot. A late "starting" reply must never undo a ready notification.
      if (stateEvents === 0) takeHostState(initial);
      platform().log('info', `session: startup host state ${get().hostState.phase}`);
    } catch (error) {
      const reason = `${tz('Could not connect to the engine', '无法连接引擎')}: ${String(error)}`;
      if (stateEvents === 0) takeHostState({ phase: 'failed', reason });
      platform().log('error', reason);
    }
  }

  /** For tests and the export run. */
  async function syncAiRuntimeFromSettings(): Promise<void> {
    const api = hostPort();
    if (!api.configureAiRuntime || get().hostState.phase !== 'ready') return;
    const st = settingsStore.getState();
    try {
      const res = await api.configureAiRuntime({
        ep_preference: st.aiEpPreference,
        idle_timeout_secs: st.aiIdleTimeoutSecs,
        smart_cli_path: st.aiSmartCliPath.trim(),
        smart_model_path: st.aiSmartModelPath.trim(),
      });
      const curHello = get().hello;
      if (curHello && res?.ai_runtime) {
        set({ hello: { ...curHello, ai_runtime: res.ai_runtime } });
      }
    } catch {
      /* keep session flowing if older/mock host rejects */
    }
  }

  return { connect, syncAiRuntimeFromSettings };
}
