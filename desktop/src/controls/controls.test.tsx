// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
vi.mock('../state/session', () => ({ beginGesture: vi.fn() }));
import { NumberField, ScrubSlider, signed } from './controls';

let root: Root, div: HTMLDivElement;
beforeEach(() => {
  vi.stubGlobal('React', React); vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
});
afterEach(async () => { await act(async () => root.unmount()); div.remove(); vi.unstubAllGlobals(); });

async function type(field: HTMLInputElement, value: string) {
  await act(async () => field.focus());
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, value);
    field.dispatchEvent(new Event('input', { bubbles: true }));
  });
}
async function enter(field: HTMLInputElement) {
  await act(async () => field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
}

it('keeps a formatted negative slider value without committing unchanged focus', async () => {
  const change = vi.fn();
  await act(async () => root.render(<ScrubSlider label="Exposure" value={-2} range={[-5, 5]} format={signed(1)} onChange={change} />));
  const field = div.querySelector('input')!;
  await act(async () => field.focus());
  await enter(field);
  expect(change).not.toHaveBeenCalled();
  expect(field.value).toBe('−2.0');
});

it.each(['-2.5', '−2,5'])('commits signed slider input %s on Enter and ordinary blur', async (draft) => {
  const change = vi.fn();
  await act(async () => root.render(<ScrubSlider label="Angle" value={0} range={[-5, 5]} format={(v) => signed(1)(v) + '°'} onChange={change} />));
  const field = div.querySelector('input')!;
  await type(field, draft + '°'); await enter(field);
  expect(change).toHaveBeenLastCalledWith(-2.5);
  await type(field, draft + '°'); await act(async () => field.blur());
  expect(change).toHaveBeenCalledTimes(2);
  expect(change).toHaveBeenLastCalledWith(-2.5);
});

it('accepts Unicode minus and decimal comma in unit fields', async () => {
  const commit = vi.fn();
  await act(async () => root.render(<NumberField value={0} decimals={1} onCommit={commit} />));
  const field = div.querySelector('input')!;
  await type(field, '−2,5'); await enter(field);
  expect(commit).toHaveBeenLastCalledWith(-2.5);
});

it('does not submit a unit draft after its control becomes disabled', async () => {
  const commit = vi.fn();
  await act(async () => root.render(<NumberField value={24} decimals={1} onCommit={commit} />));
  const field = div.querySelector('input')!;
  await type(field, '50');
  await act(async () => root.render(<NumberField value={24} decimals={1} onCommit={commit} disabled />));
  await enter(field);
  await act(async () => field.dispatchEvent(new FocusEvent('focusout', { bubbles: true })));
  expect(commit).not.toHaveBeenCalled();
});

it('coalesces 30 same-frame pointermove drags into at most 1 rAF onChange and flushes final value on pointerup', async () => {
  const rafQueue: FrameRequestCallback[] = [];
  let nextRafId = 1;
  const cancelledIds = new Set<number>();
  const rafMap = new Map<number, FrameRequestCallback>();
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
    const id = nextRafId++;
    rafMap.set(id, cb);
    rafQueue.push(cb);
    return id;
  });
  vi.stubGlobal('cancelAnimationFrame', (id: number) => {
    cancelledIds.add(id);
    rafMap.delete(id);
  });

  const change = vi.fn();
  const commit = vi.fn();
  await act(async () => root.render(<ScrubSlider label="Exposure" value={0} range={[-5, 5]} onChange={change} onCommit={commit} />));
  const track = div.querySelector('.scrub') as HTMLDivElement;
  track.setPointerCapture = vi.fn();
  track.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 20, right: 100, bottom: 20, x: 0, y: 0, toJSON: () => ({}) });

  await act(async () => {
    track.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: 50, pointerId: 1 }));
  });
  expect(change).toHaveBeenCalledTimes(1);
  expect(change).toHaveBeenLastCalledWith(0);

  // Fire 30 rapid pointermove events within a single animation frame.
  await act(async () => {
    for (let i = 1; i <= 30; i++) {
      track.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: 50 + i, pointerId: 1 }));
    }
  });
  // Before the animation frame runs, no extra onChange calls should have happened.
  expect(change).toHaveBeenCalledTimes(1);

  // Flush the single queued animation frame -> at most 1 onChange with the latest value (clientX = 80 -> +3.0).
  await act(async () => {
    for (const [id, cb] of [...rafMap.entries()]) {
      if (!cancelledIds.has(id)) {
        rafMap.delete(id);
        cb(16);
      }
    }
  });
  expect(change).toHaveBeenCalledTimes(2);
  expect(change).toHaveBeenLastCalledWith(3);

  // Queue another move and release immediately before rAF fires: must cancel rAF and flush final value.
  await act(async () => {
    track.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: 90, pointerId: 1 }));
    track.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, clientX: 90, pointerId: 1 }));
  });
  expect(change).toHaveBeenCalledTimes(3);
  expect(change).toHaveBeenLastCalledWith(4);
  expect(commit).toHaveBeenCalledTimes(1);
  expect(commit).toHaveBeenLastCalledWith(4);
  expect(rafMap.size).toBe(0);
});

it.each(['ready', 'busy', 'stale'] as const)('keeps one pending slider value and handles a %s owner', async (end) => {
  let raf: FrameRequestCallback | undefined;
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { raf = cb; return 1; });
  vi.stubGlobal('cancelAnimationFrame', () => { raf = undefined; });
  const change = vi.fn(), commit = vi.fn();
  let state: 'ready' | 'busy' | 'stale' = 'busy';
  function Slider() {
    const [value, setValue] = React.useState(0);
    return <ScrubSlider label="Shadows" value={value} range={[-100, 100]}
      onChange={v => { change(v); setValue(v); }} onCommit={commit} dragGuard={() => () => state} />;
  }
  await act(async () => root.render(<Slider />));
  const track = div.querySelector('.scrub') as HTMLDivElement;
  track.setPointerCapture = vi.fn();
  track.getBoundingClientRect = () => new DOMRect(0, 0, 100, 20);
  const pointer = (name: string, clientX: number) => act(async () => {
    track.dispatchEvent(new PointerEvent(name, { bubbles: true, button: 0, clientX, pointerId: 1 }));
  });
  const tick = () => act(async () => { const run = raf!; raf = undefined; run(16); });
  await pointer('pointerdown', 50);
  await pointer('pointermove', 60);
  await tick();
  await pointer('pointermove', 75);
  await tick();
  expect(track.getAttribute('aria-valuenow')).toBe('50');
  expect(change.mock.calls).toEqual([[0]]);
  state = end;
  if (end === 'ready') {
    await tick();
    expect(change.mock.calls).toEqual([[0], [50]]);
  }
  await pointer('pointerup', 75);
  expect(change.mock.calls).toEqual(end === 'stale' ? [[0]] : [[0], [50]]);
  expect(commit.mock.calls).toEqual(end === 'stale' ? [] : [[50]]);
  expect(raf).toBeUndefined();
});
