// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { HelpTip } from './HelpTip';

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

describe('HelpTip', () => {
  it('renders an accessible info button without bubbling clicks to parent headers', () => {
    const parentClick = vi.fn();
    act(() => {
      root.render(
        <div onClick={parentClick}>
          <HelpTip text="Detailed explanation" label="More details" testId="info-tip" />
        </div>,
      );
    });
    const btn = container.querySelector('[data-testid="info-tip"]') as HTMLButtonElement | null;
    expect(btn).not.toBeNull();
    expect(btn!.getAttribute('aria-label')).toBe('More details');
    act(() => btn!.click());
    expect(parentClick).not.toHaveBeenCalled();
  });
});
