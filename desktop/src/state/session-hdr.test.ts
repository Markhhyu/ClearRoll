import { describe, expect, it } from 'vitest';
import type { HelloResult } from '@shared/protocol';
import { hdrPreviewStatus, sessionStore, type SessionState } from './session';

const initial = sessionStore.getState();
const ready: SessionState = {
  ...initial,
  selection: 'sample.arw',
  engineSession: 'photo',
  sidecar: { ...initial.sidecar, processVersion: 2 },
  hello: { methods: ['render_linear_print', 'prepare_linear_view'], process_versions: [1, 2] } as HelloResult,
  hdrOutput: 'extended',
};

describe('HDR preview explanation', () => {
  it('only reports active after the extended frame is submitted', () => {
    expect(hdrPreviewStatus(initial)).toBe('NoPhoto');
    expect(hdrPreviewStatus(ready)).toBe('Waiting');
    expect(hdrPreviewStatus({ ...ready, hdrPreviewActive: true })).toBe('Active');
    expect(hdrPreviewStatus({ ...ready, hdrOutput: 'sdr' })).toBe('Display');
    expect(hdrPreviewStatus({ ...ready, hdrOutput: 'standardCanvas' })).toBe('Canvas');
  });

  it('explains the current editing constraint before suggesting a display change', () => {
    const state = { ...ready, hdrOutput: 'sdr' as const };
    expect(hdrPreviewStatus({ ...state, softProof: { ...state.softProof, enabled: true } })).toBe('Proof');
    expect(hdrPreviewStatus({ ...state, view: { ...state.view, fit: false } })).toBe('Fit');
    expect(hdrPreviewStatus({ ...state, tool: 'crop' })).toBe('Crop');
    expect(hdrPreviewStatus({ ...state, comparing: true })).toBe('Original');
    expect(hdrPreviewStatus({ ...state, showingOriginal: true })).toBe('Original');
    expect(hdrPreviewStatus({ ...state, retouchActive: true })).toBe('Retouch');
    expect(hdrPreviewStatus({ ...state, exportOpen: true })).toBe('Export');
  });

  it('distinguishes PV1 from unavailable host support without throwing', () => {
    expect(hdrPreviewStatus({ ...ready, sidecar: { ...ready.sidecar, processVersion: 1 } })).toBe('Process');
    expect(hdrPreviewStatus({ ...ready, hello: null })).toBe('Unsupported');
    expect(hdrPreviewStatus({ ...ready, hello: { ...ready.hello!, methods: [] } })).toBe('Unsupported');
  });
});
