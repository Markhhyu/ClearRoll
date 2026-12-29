// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { decodeCatalog } from '@shared/catalog';
import { updateSamples } from '@shared/samples';
import { SampleDesk } from './SampleDesk';

const mock = vi.hoisted(() => ({
  state: {} as { catalog: ReturnType<typeof decodeCatalog>; selection: string[]; busy: null; thumbs: Record<string, string> },
  change: vi.fn(), load: vi.fn(),
}));
vi.mock('../state/library', () => ({
  useLibrary: (selector: (s: typeof mock.state) => unknown) => selector(mock.state),
  changeSamples: mock.change, loadVisibleThumbnails: mock.load, importSampleFiles: vi.fn(),
}));
vi.mock('../platform', () => ({ platform: () => ({}) }));

let root: Root, container: HTMLDivElement;
const paths = ['/synthetic/a.jpg', '/synthetic/b.jpg'];
beforeEach(() => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.clearAllMocks();
  let catalog = decodeCatalog({ entries: paths.map(path => ({ path })) }, 1);
  catalog = updateSamples(catalog, [paths[0]!], { action: 'tag', tag: 'PortraitLight' });
  catalog = updateSamples(catalog, [paths[1]!], { action: 'tag', tag: 'portraitlight' });
  mock.state = { catalog, selection: [], busy: null, thumbs: {} };
  mock.change.mockResolvedValue(undefined);
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

it('shows a single tag option and permits removing it from both selected aliases', async () => {
  await act(async () => root.render(<SampleDesk />));
  const select = container.querySelector<HTMLSelectElement>('[data-testid="samples-filter"]')!;
  const options = [...select.options].filter(o => o.textContent?.toLowerCase() === 'portraitlight');
  expect(options).toHaveLength(1);
  await act(async () => {
    select.value = options[0]!.value;
    select.dispatchEvent(new Event('change', { bubbles: true }));
  });
  const cards = [...container.querySelectorAll<HTMLButtonElement>('[data-testid="sample-card"]')];
  expect(cards).toHaveLength(2);
  await act(async () => { cards[0]!.click(); });
  await act(async () => { cards[1]!.click(); });
  const tags = [...container.querySelectorAll<HTMLButtonElement>('[data-testid="sample-tag"]')]
    .filter(b => b.textContent?.toLowerCase() === 'portraitlight');
  expect(tags).toHaveLength(1);
  expect(tags[0]!.getAttribute('aria-pressed')).toBe('true');
  await act(async () => { tags[0]!.click(); });
  expect(mock.change).toHaveBeenCalledExactlyOnceWith(paths, { action: 'untag', tag: 'PortraitLight' });
});
