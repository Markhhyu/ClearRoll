// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type * as PackTypes from '../ports/packs';
import type { PackInstallOptions, PackInstallResult } from '../ports/packs';

const mocks = vi.hoisted(() => ({
  list: vi.fn(), pick: vi.fn(), pickArchive: vi.fn(), install: vi.fn(), repositoryList: vi.fn(), repositoryInstall: vi.fn(),
  cancelInstall: vi.fn(), uninstall: vi.fn(), uninstallImpact: vi.fn(), setActive: vi.fn(), setIgnored: vi.fn(),
  refreshPackCatalog: vi.fn(), refreshPackPresets: vi.fn(), bootPackBorders: vi.fn(),
}));
vi.mock('../ports/packs', async (importOriginal) => ({
  ...await importOriginal<typeof PackTypes>(),
  packPort: () => mocks,
}));
vi.mock('../platform', () => ({ platform: () => ({ pickFiles: mocks.pick, pickPackArchive: mocks.pickArchive }) }));
vi.mock('../state/borders', () => ({ bootPackBorders: mocks.bootPackBorders }));
vi.mock('../state/presets', () => ({ refreshPackPresets: mocks.refreshPackPresets }));
vi.mock('../state/session', () => ({ refreshPackCatalog: mocks.refreshPackCatalog }));
import { PACK_INSTALL_CANCELLED } from '../ports/packs';
import { PacksSettings } from './PacksSettings';

let root: Root;
let div: HTMLDivElement;
const button = (label: string) => [...div.querySelectorAll('button')].find((el) => el.textContent === label);
beforeEach(async () => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.resetAllMocks();
  mocks.list.mockResolvedValue({ root: 'C:/Packs', packs: [] });
  mocks.pick.mockResolvedValue(['C:/test.zip']);
  mocks.pickArchive.mockResolvedValue('C:/archive.ZIP');
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
  await act(async () => root.render(<PacksSettings />));
});
afterEach(async () => { await act(async () => root.unmount()); div.remove(); vi.unstubAllGlobals(); });

it('introduces each installed model by its purpose and keeps management collapsed', async () => {
  const packs = [
    { id: 'example.fast', name: 'Big-LaMa Fast Object Removal (FP16)', modelTask: 'inpaint-fast' },
    { id: 'example.subject', name: 'BiRefNet Lite Subject Segmentation (FP16)', modelTask: 'subject-segmentation' },
    { id: 'example.smart', name: 'Smart Object Removal (SD 1.5 Inpaint Q8)', modelTask: 'inpaint-smart' },
  ].map((model) => ({ ...model, kind: 'model', version: '1.0.0', active: '1.0.0', provenance: 'measured' }));
  mocks.list.mockResolvedValue({ root: 'C:/Packs', packs });
  await act(async () => { root.unmount(); root = createRoot(div); root.render(<PacksSettings />); });

  const cards = [...div.querySelectorAll('article')];
  expect(cards.map((card) => card.querySelector('h4')?.textContent)).toEqual(['Fast removal', 'AI subject masks', 'Smart removal']);
  expect(cards[1]?.querySelector('p')?.textContent).toContain('separate a person or object from the background');
  expect(div.querySelectorAll('details:not([open])')).toHaveLength(3);
  expect(div.textContent).toContain('BiRefNet Lite Subject Segmentation (FP16)');
  expect(button('Ignore update')).toBeUndefined();
  expect(button('Ignore this version')).toBeUndefined();
});

it('distinguishes the recommended subject model from the legacy download', async () => {
  const packs = [
    { id: 'app.spektralab.model.isnet-general-use', name: 'ISNet' },
    { id: 'app.clearroll.model.birefnet-lite', name: 'BiRefNet Lite' },
  ].map((item) => ({ ...item, kind: 'model', version: '1.0.1', author: 'ClearRoll', size: 1024 }));
  mocks.repositoryList.mockResolvedValue({ configured: true, packs });
  await act(async () => button('Check signed repository')!.click());
  const cards = Array.from(div.querySelectorAll('[data-testid="pack-card"]'));
  expect(cards[0]?.getAttribute('aria-label')).toBe('BiRefNet Lite');
  expect(cards[0]?.textContent).toContain('Recommended');
  expect(cards[1]?.textContent).toContain('Legacy');
  for (const card of cards) expect(card.textContent).toContain('Only one of BiRefNet Lite and ISNet');
});

it('offers an ignore action for an available update and can clear the saved choice', async () => {
  const pack = { id: 'org.example.library', name: 'Library', kind: 'profile', version: '1.0.0', active: '1.0.0' };
  const update = { ...pack, version: '2.0.0', author: 'Tests' };
  mocks.list.mockResolvedValue({ root: 'C:/Packs', packs: [pack] });
  mocks.repositoryList.mockResolvedValue({ configured: true, packs: [update] });
  await act(async () => { root.unmount(); root = createRoot(div); root.render(<PacksSettings />); });
  expect(button('Ignore this version')).toBeUndefined();
  await act(async () => button('Check signed repository')!.click());
  await act(async () => div.querySelector('summary')!.click());
  mocks.list.mockResolvedValue({ root: 'C:/Packs', packs: [{ ...pack, ignoredVersions: ['2.0.0'] }] });
  await act(async () => button('Ignore this version')!.click());
  expect(mocks.setIgnored).toHaveBeenCalledWith(pack.id, '2.0.0', true);
  expect(button('Ignore this version')).toBeUndefined();

  await act(async () => div.querySelector('summary')!.click());
  await act(async () => button('Stop ignoring')!.click());
  expect(mocks.setIgnored).toHaveBeenCalledWith(pack.id, '2.0.0', false);
});

it('selects a content-pack ZIP with the archive picker, not the photograph picker', async () => {
  mocks.install.mockResolvedValue({ name: 'Test pack', version: '1.0.0' });
  await act(async () => button('Install or update from ZIP…')!.click());
  expect(mocks.pickArchive).toHaveBeenCalledWith('Install content pack');
  expect(mocks.pick).not.toHaveBeenCalled();
  expect(mocks.install).toHaveBeenCalledWith('C:/archive.ZIP', expect.anything());
});

it('leaves the installed packs untouched when the archive picker is cancelled', async () => {
  mocks.pickArchive.mockResolvedValueOnce(null);
  await act(async () => button('Install or update from ZIP…')!.click());
  expect(mocks.install).not.toHaveBeenCalled();
});

it('shows native staged progress and waits for confirmed cancellation before saying nothing changed', async () => {
  let stop!: (reason: string) => void;
  let options!: PackInstallOptions;
  mocks.install.mockImplementation((_path, opts) => {
    options = opts;
    return new Promise((_resolve, reject) => { stop = reject; });
  });
  mocks.cancelInstall.mockResolvedValue('accepted');
  await act(async () => button('Install or update from ZIP…')!.click());
  expect(button('Cancel installation')!.disabled).toBe(true); // native hasn't registered the job yet
  await act(async () => options.onProgress({ stage: 'staging', completed: 1, total: 2, cancellable: true }));
  const progress = div.querySelector('progress')!;
  expect(progress.value / progress.max).toBe(0.5);
  expect(div.textContent).toContain('Preparing files…');
  await act(async () => button('Cancel installation')!.click());
  expect(mocks.cancelInstall).toHaveBeenCalledWith(options.operationId);
  expect(div.textContent).toContain('Cancelling installation…');
  expect(div.textContent).not.toContain('Installation cancelled.');
  await act(async () => stop(PACK_INSTALL_CANCELLED));
  expect(div.textContent).toContain('Installation cancelled. Installed versions were not changed.');
  expect(div.querySelector('[role="alert"]')).toBeNull();
  expect(mocks.refreshPackCatalog).not.toHaveBeenCalled();
});

it('reports a successful repository install even when cancellation arrives too late', async () => {
  let finish!: (value: PackInstallResult) => void;
  let options!: PackInstallOptions;
  const pack = { id: 'org.example.film', version: '1.0.0', name: 'Film example', kind: 'profile', app: '>=2.3', license: 'CC0', provenance: 'estimated', author: 'Tests' };
  mocks.repositoryList.mockResolvedValue({ configured: true, packs: [pack] });
  mocks.repositoryInstall.mockImplementation((_id, _version, opts) => {
    options = opts;
    return new Promise((resolve) => { finish = resolve; });
  });
  mocks.cancelInstall.mockResolvedValue('too_late');
  await act(async () => button('Check signed repository')!.click());
  await act(async () => button('Install')!.click());
  await act(async () => options.onProgress({ stage: 'downloading', completed: 20, total: 25, cancellable: true }));
  expect(div.textContent).toContain('Downloading the pack…');
  await act(async () => button('Cancel installation')!.click());
  expect(div.textContent).toContain('Finishing; the installation result is pending.');
  await act(async () => options.onProgress({ stage: 'committing', cancellable: false }));
  expect(button('Cancel installation')!.disabled).toBe(true);
  await act(async () => finish(pack));
  expect(div.textContent).toContain('Film example 1.0.0');
  expect(div.textContent).not.toContain('Installation cancelled.');
  expect(mocks.refreshPackCatalog).toHaveBeenCalledOnce();
});

it('shows a retryable failure and does not refresh the active install', async () => {
  mocks.install.mockRejectedValue('cannot write pack index');
  await act(async () => button('Install or update from ZIP…')!.click());
  expect(div.querySelector('[role="alert"]')?.textContent).toContain(
    'Installation did not finish. Check the installed versions before retrying. cannot write pack index');
  expect(button('Install or update from ZIP…')!.disabled).toBe(false);
  expect(mocks.refreshPackCatalog).not.toHaveBeenCalled();
});

it('confirms a single version and lists blocked dependent packs before removing it', async () => {
  const pack = { id: 'org.example.library', name: 'Library', version: '2.0.0', active: '2.0.0',
    installed: [{ version: '2.0.0' }, { version: '1.0.0' }] };
  mocks.list.mockResolvedValue({ root: 'C:/Packs', packs: [pack] });
  mocks.uninstallImpact.mockResolvedValue(['org.example.dependent']);
  mocks.uninstall.mockResolvedValue(undefined);
  await act(async () => { root.unmount(); root = createRoot(div); root.render(<PacksSettings />); });
  await act(async () => div.querySelector('summary')!.click());
  await act(async () => button('Remove version…')!.click());
  expect(mocks.uninstallImpact).toHaveBeenCalledWith(pack.id, '2.0.0');
  expect(div.textContent).toContain('org.example.dependent');
  expect(div.textContent).toContain('No replacement will be selected automatically.');
  expect(mocks.uninstall).not.toHaveBeenCalled();
  await act(async () => button('Remove 2.0.0')!.click());
  expect(mocks.uninstall).toHaveBeenCalledWith(pack.id, '2.0.0');
  expect(mocks.refreshPackCatalog).toHaveBeenCalledOnce();
});

it('refreshes the pack list when the removal committed but physical cleanup failed', async () => {
  const pack = { id: 'org.example.library', name: 'Library', version: '2.0.0', active: '2.0.0',
    installed: [{ version: '2.0.0' }, { version: '1.0.0' }] };
  mocks.list.mockResolvedValue({ root: 'C:/Packs', packs: [pack] });
  mocks.uninstallImpact.mockResolvedValue([]);
  mocks.uninstall.mockImplementation(async () => {
    mocks.list.mockResolvedValue({ root: 'C:/Packs', packs: [] });
    throw new Error('Removed from the pack index, but could not clean up');
  });
  await act(async () => { root.unmount(); root = createRoot(div); root.render(<PacksSettings />); });
  await act(async () => div.querySelector('summary')!.click());
  await act(async () => button('Uninstall…')!.click());
  await act(async () => button('Uninstall all versions')!.click());
  expect(mocks.uninstall.mock.calls).toEqual([[pack.id]]);
  expect(div.textContent).toContain('No packs installed.');
  expect(div.querySelector('[role="alert"]')?.textContent).toContain('could not clean up');
});

it('auto-checks the signed repository once when requested and displays pack size', async () => {
  expect(mocks.repositoryList).not.toHaveBeenCalled();
  const pack = {
    id: 'app.spektralab.model.isnet-general-use',
    version: '1.0.0',
    name: 'ISNet Subject Segmentation (FP16)',
    kind: 'model',
    app: '>=3 <4',
    license: 'Apache-2.0',
    provenance: 'measured',
    author: 'ClearRoll contributors',
    size: 97_366_551,
  };
  mocks.repositoryList.mockResolvedValue({ configured: true, packs: [pack] });
  const onAutoChecked = vi.fn();
  await act(async () => {
    root.render(<PacksSettings autoCheck onAutoChecked={onAutoChecked} />);
  });
  expect(onAutoChecked).toHaveBeenCalledOnce();
  expect(mocks.repositoryList).toHaveBeenCalledOnce();
  expect(div.querySelector('article h4')?.textContent).toBe('AI subject masks');
  expect(div.textContent).toContain('ISNet Subject Segmentation (FP16)');
  expect(div.textContent).toContain('92.9 MB');
});
