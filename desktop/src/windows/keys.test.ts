// Trap 32: a single-key shortcut must not fire from inside a text field.
import { describe, expect, it, vi } from 'vitest';
import { chord, isTypingKey, webviewOwnsMenuKeys, installKeys } from './keys';
import { SHORTCUT_GROUPS } from './shortcuts';

const field = { tagName: 'INPUT', type: 'text', isContentEditable: false } as unknown as EventTarget;
const checkbox = { tagName: 'INPUT', type: 'checkbox', isContentEditable: false } as unknown as EventTarget;
const div = { tagName: 'DIV', isContentEditable: false } as unknown as EventTarget;
const k = (key: string, target: EventTarget | null, mods: Partial<{ ctrlKey: boolean; altKey: boolean; shiftKey: boolean; metaKey: boolean }> = {}) => ({
  key,
  target,
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  shiftKey: false,
  ...mods,
});

describe('typing-key guard', () => {
  it('hands arrows, letters and delete to a focused field', () => {
    for (const key of ['ArrowLeft', 'ArrowRight', 'v', 'c', 'Backspace', ',', '.']) expect(isTypingKey(k(key, field))).toBe(true);
  });
  it('control (the control), and an unfocused canvas, still reach the shortcuts', () => {
    expect(isTypingKey(k('ArrowLeft', div))).toBe(false);
    expect(isTypingKey(k('ArrowLeft', checkbox))).toBe(false);
    expect(isTypingKey(k('z', field, { ctrlKey: true }))).toBe(false);
    expect(isTypingKey(k('Escape', field))).toBe(false);
    expect(isTypingKey(k('Enter', field))).toBe(false);
  });
  it('names chords the way the table does', () => {
    expect(chord(k('ArrowLeft', div))).toBe('arrowleft');
    expect(chord(k('C', div, { ctrlKey: true, shiftKey: true }))).toBe('ctrl+shift+c');
    expect(chord(k('[', div, { ctrlKey: true, altKey: true }))).toBe('ctrl+alt+[');
  });
});


it('Delete removes the picked frames from the roll, but not from inside a text field', async () => {
  const { sessionStore } = await import('../state/session');
  const callbacks: ((e: KeyboardEvent) => void)[] = [];
  vi.stubGlobal('window', { addEventListener: (_: string, cb: (e: KeyboardEvent) => void) => callbacks.push(cb), removeEventListener: () => {} });
  const dispose = installKeys();
  const frame = (n: number) => ({ path: `/roll/${n}.ARW`, name: `${n}.ARW`, size: 1, mtime_ms: 0 });
  const fire = (target: EventTarget) => {
    const e = { ...k('Delete', target), preventDefault: vi.fn() };
    callbacks[0]!(e as unknown as KeyboardEvent);
    return e;
  };
  try {
    sessionStore.setState({ frames: [frame(1), frame(2), frame(3)], picked: ['/roll/2.ARW'], selection: null, batchExporting: false, exportOpen: false, settingsOpen: false, aboutOpen: false });
    expect(fire(field).preventDefault).not.toHaveBeenCalled();
    expect(sessionStore.getState().frames).toHaveLength(3);
    // A held key repeats: only the first press counts.
    const held = { ...k('Delete', div), repeat: true, preventDefault: vi.fn() };
    callbacks[0]!(held as unknown as KeyboardEvent);
    expect(held.preventDefault).toHaveBeenCalled();
    expect(sessionStore.getState().frames).toHaveLength(3);
    // Mid-crop the key is not a removal either.
    sessionStore.setState({ tool: 'crop' });
    fire(div);
    expect(sessionStore.getState().frames).toHaveLength(3);
    sessionStore.setState({ tool: 'select' });
    expect(fire(div).preventDefault).toHaveBeenCalled();
    expect(sessionStore.getState().frames.map((f) => f.name)).toEqual(['1.ARW', '3.ARW']);
    expect(sessionStore.getState().picked).toEqual([]);
  } finally {
    dispose(); vi.unstubAllGlobals();
    sessionStore.setState({ frames: [], picked: [], selection: null });
  }
});

it('Windows routes menu keys through WebView2; Linux keeps its native accelerators', () => {
  expect(webviewOwnsMenuKeys('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBe(true);
  expect(webviewOwnsMenuKeys('Mozilla/5.0 (X11; Linux x86_64)')).toBe(false);
});


it('window Ctrl shortcuts execute once, text editing stays in fields, and batches block edits', async () => {
  const { sessionStore } = await import('../state/session');
  const { settingsStore } = await import('../state/settings');
  const callbacks: ((e: KeyboardEvent) => void)[] = [];
  vi.stubGlobal('window', { addEventListener: (_: string, cb: (e: KeyboardEvent) => void) => callbacks.push(cb), removeEventListener: () => {} });
  vi.useFakeTimers();
  const dispose = installKeys();
  const fire = (key: string, mods: { shiftKey?: boolean; altKey?: boolean } = {}, target = div) => {
    const e = { ...k(key, target, { ctrlKey: true, ...mods }), preventDefault: vi.fn() };
    callbacks[0]!(e as unknown as KeyboardEvent);
    return e;
  };
  try {
    sessionStore.setState({ batchExporting: false, exportOpen: false, settingsOpen: false, aboutOpen: false, view: { fit: false, zoom: 1, cx: 0.5, cy: 0.5 } });
    settingsStore.getState().set('leftCollapsed', false);
    settingsStore.getState().set('rightCollapsed', false);
    fire('b');
    expect(settingsStore.getState().leftCollapsed).toBe(true);
    fire('b');
    expect(settingsStore.getState().leftCollapsed).toBe(false);
    const strip = settingsStore.getState().filmstripCollapsed;
    fire('F', { shiftKey: true });
    expect(settingsStore.getState().filmstripCollapsed).toBe(!strip);
    fire('=');
    expect(sessionStore.getState().view.zoom).toBeGreaterThan(1);
    fire('-');
    expect(sessionStore.getState().view.zoom).toBe(1);
    const turns = sessionStore.getState().sidecar.geometry.quarterTurns;
    fire(']', { altKey: true });
    expect(sessionStore.getState().sidecar.geometry.quarterTurns).not.toBe(turns);
    fire('[', { altKey: true });
    expect(sessionStore.getState().sidecar.geometry.quarterTurns).toBe(turns);
    expect(fire('a', {}, field).preventDefault).not.toHaveBeenCalled();
    sessionStore.setState({ batchExporting: true });
    expect(fire('b').preventDefault).not.toHaveBeenCalled();
    expect(settingsStore.getState().leftCollapsed).toBe(false);
  } finally {
    dispose(); vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals();
    sessionStore.setState({ batchExporting: false });
    settingsStore.getState().set('filmstripCollapsed', false);
  }
});

it('blocks editor shortcuts while LibraryView is open and guards Delete/Escape for brush and retouch modes', async () => {
  const { sessionStore } = await import('../state/session');
  const { libraryStore } = await import('../state/library');
  const callbacks: ((e: KeyboardEvent) => void)[] = [];
  vi.stubGlobal('window', { addEventListener: (_: string, cb: (e: KeyboardEvent) => void) => callbacks.push(cb), removeEventListener: () => {} });
  const dispose = installKeys();
  const frame = (n: number) => ({ path: `/roll/${n}.ARW`, name: `${n}.ARW`, size: 1, mtime_ms: 0 });
  const fire = (key: string, mods: Partial<{ ctrlKey: boolean; shiftKey: boolean; altKey: boolean }> = {}) => {
    const e = { ...k(key, div, mods), preventDefault: vi.fn() };
    callbacks[0]!(e as unknown as KeyboardEvent);
    return e;
  };
  try {
    sessionStore.setState({
      frames: [frame(1), frame(2)],
      picked: ['/roll/1.ARW'],
      selection: '/roll/1.ARW',
      tool: 'select',
      brushMaskId: null,
      retouchActive: false,
      retouchBusy: false,
      retouchDraft: { mode: 'fast', radius: 0.03, feather: 0.25, erase: false, protectSubject: false, strokes: [] },
      batchExporting: false,
      exportOpen: false,
      settingsOpen: false,
      aboutOpen: false,
      shortcutsOpen: false,
      historyOpen: false,
    });

    // While LibraryView is open, editor Delete / single keys must NOT touch the hidden Develop frame.
    libraryStore.setState({ open: true });
    expect(fire('Delete').preventDefault).not.toHaveBeenCalled();
    expect(sessionStore.getState().frames).toHaveLength(2);
    expect(fire('c').preventDefault).not.toHaveBeenCalled();
    expect(sessionStore.getState().tool).toBe('select');
    // Global Escape still closes a modal open over LibraryView.
    sessionStore.setState({ settingsOpen: true });
    expect(fire('Escape').preventDefault).toHaveBeenCalled();
    expect(sessionStore.getState().settingsOpen).toBe(false);
    libraryStore.setState({ open: false });

    // Delete is blocked during active brush mask or retouch painting.
    sessionStore.setState({ brushMaskId: 'mask-1' });
    fire('Delete');
    expect(sessionStore.getState().frames).toHaveLength(2);
    // Escape exits brushMaskId.
    fire('Escape');
    expect(sessionStore.getState().brushMaskId).toBeNull();

    // Delete is blocked during retouchActive; Escape closes open settings before touching retouch draft.
    sessionStore.setState({
      retouchActive: true,
      settingsOpen: true,
      retouchDraft: {
        mode: 'fast', radius: 0.03, feather: 0.25, erase: false, protectSubject: false,
        strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }],
      },
    });
    fire('Delete');
    expect(sessionStore.getState().frames).toHaveLength(2);
    fire('Escape');
    expect(sessionStore.getState().settingsOpen).toBe(false);
    expect(sessionStore.getState().retouchDraft.strokes).toHaveLength(1);
    expect(sessionStore.getState().retouchActive).toBe(true);
    // Next Escape clears strokes; second Escape exits retouch mode.
    fire('Escape');
    expect(sessionStore.getState().retouchDraft.strokes).toHaveLength(0);
    expect(sessionStore.getState().retouchActive).toBe(true);
    fire('Escape');
    expect(sessionStore.getState().retouchActive).toBe(false);
  } finally {
    dispose(); vi.unstubAllGlobals();
    libraryStore.setState({ open: false });
    sessionStore.setState({ frames: [], picked: [], selection: null, brushMaskId: null, retouchActive: false, settingsOpen: false });
  }
});

it('documents Ctrl+H, Ctrl+0, and brush size brackets in SHORTCUT_GROUPS', () => {
  const keys = SHORTCUT_GROUPS.flatMap((group) => group.items.map((item) => item.keys));
  expect(keys.some((k) => k.includes('Ctrl+H'))).toBe(true);
  expect(keys.some((k) => k.includes('Ctrl+0'))).toBe(true);
  expect(keys.some((k) => k.includes('[') && k.includes(']') && !k.includes('Alt'))).toBe(true);
});
