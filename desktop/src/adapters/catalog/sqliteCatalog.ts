import type { ContentStatus } from '@shared/outputIdentity';
// sqliteCatalog.ts — the catalogue in SQLite, with the JSON store as the
// migration path and the browser fallback.
//
// On the desktop the first load finds an empty database, reads the legacy
// `catalog.json`, writes it into SQLite and continues. After that every save is
// one transaction via `catalog_db_save`; thumbnails stay platform commands.

import { invoke } from '@tauri-apps/api/core';
import { decodeCatalog, encodeCatalog, type Catalog } from '@shared/catalog';
import { inTauri } from '../../host/transport';
import { createPlatformCatalogPort, type CatalogPage, type CatalogPort } from '../../ports/catalog';

interface CatalogSnapshotPage {
  entries: unknown[];
  nextRow?: number | null;
  agentRevision?: number;
}

const CATALOG_PAGE_SIZE = 1000;

export function createSqliteCatalogPort(): CatalogPort {
  const legacy = createPlatformCatalogPort();
  let sqliteReady = false;
  return {
    supportsNativeQuery: () => inTauri() && sqliteReady,
    agentRevision: () => inTauri() ? invoke<number>('catalog_agent_revision') : Promise.resolve(0),
    pendingOutputStatus: files => inTauri() && sqliteReady
      ? invoke<ContentStatus[]>('catalog_pending_output_status', { files })
      : Promise.resolve(files.map(() => 'unknown')),
    outputStatus: (projectId, files) => inTauri() && sqliteReady
      ? invoke<ContentStatus[]>('catalog_output_status', { projectId, files })
      : Promise.resolve(files.map(() => 'unknown')),
    async query(query) {
      if (!inTauri()) return legacy.query(query);
      const page = await invoke<CatalogPage>('catalog_db_query', { query });
      return { entries: decodeCatalog({ entries: page.entries }).entries, nextCursor: page.nextCursor };
    },
    async load(mode) {
      if (mode !== 'existing') sqliteReady = false;
      if (!inTauri()) return legacy.load();
      let document: CatalogSnapshotPage | null = null;
      try {
        document = await invoke<CatalogSnapshotPage | null>('catalog_db_load', { limit: CATALOG_PAGE_SIZE });
      } catch {
        // An older shell without the command falls through to the JSON store.
      }
      if (document) {
        const entries = [...document.entries];
        let afterRow = 0;
        let nextRow = document.nextRow;
        while (nextRow != null) {
          if (!Number.isSafeInteger(nextRow) || nextRow <= afterRow) throw new Error('Invalid catalogue snapshot cursor');
          afterRow = nextRow;
          const page = await invoke<CatalogSnapshotPage | null>('catalog_db_load', { limit: CATALOG_PAGE_SIZE, afterRow });
          if (!page) throw new Error('The catalogue snapshot disappeared during loading');
          if (page.agentRevision !== document.agentRevision) throw new Error('Agent changed catalogue during loading');
          entries.push(...page.entries);
          nextRow = page.nextRow;
        }
        sqliteReady = true;
        return decodeCatalog({ ...document, entries });
      }
      if (mode === 'existing') throw new Error('Could not reload the current catalogue');
      const migrated = await legacy.load();
      if (migrated.entries.length) {
        sqliteReady = await invoke('catalog_db_save', { catalog: encodeCatalog(migrated) }).then(() => true, () => false);
      }
      return migrated;
    },
    async save(catalog: Catalog) {
      if (!inTauri()) return legacy.save(catalog);
      await invoke('catalog_db_save', { catalog: encodeCatalog(catalog) });
      sqliteReady = true;
    },
    async upsertEntries(entries, updatedAt, agentRevision) {
      if (!inTauri() || !sqliteReady) throw new Error('SQLite catalog is not initialized');
      await invoke('catalog_db_upsert_entries', { entries, updatedAt: Math.trunc(updatedAt), ...(agentRevision && { agentRevision }) });
    },
    async deleteEntries(paths, updatedAt, agentRevision) {
      if (!inTauri() || !sqliteReady) throw new Error('SQLite catalog is not initialized');
      await invoke('catalog_db_delete_entries', { paths, updatedAt: Math.trunc(updatedAt), ...(agentRevision && { agentRevision }) });
    },
    thumbSave: legacy.thumbSave,
    thumbRead: legacy.thumbRead,
    thumbRemove: legacy.thumbRemove,
  };
}
