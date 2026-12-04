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

export function createSqliteCatalogPort(): CatalogPort {
  const legacy = createPlatformCatalogPort();
  let sqliteReady = false;
  return {
    supportsNativeQuery: () => inTauri() && sqliteReady,
    async query(query) {
      if (!inTauri()) return legacy.query(query);
      const page = await invoke<CatalogPage>('catalog_db_query', { query });
      return { entries: decodeCatalog({ entries: page.entries }).entries, nextCursor: page.nextCursor };
    },
    async load() {
      sqliteReady = false;
      if (!inTauri()) return legacy.load();
      try {
        const document = await invoke<unknown>('catalog_db_load');
        if (document) {
          sqliteReady = true;
          return decodeCatalog(document);
        }
      } catch {
        // An older shell without the command falls through to the JSON store.
      }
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
    async upsertEntries(entries, updatedAt) {
      if (!inTauri() || !sqliteReady) throw new Error('SQLite catalog is not initialized');
      await invoke('catalog_db_upsert_entries', { entries, updatedAt: Math.trunc(updatedAt) });
    },
    async deleteEntries(paths, updatedAt) {
      if (!inTauri() || !sqliteReady) throw new Error('SQLite catalog is not initialized');
      await invoke('catalog_db_delete_entries', { paths, updatedAt: Math.trunc(updatedAt) });
    },
    thumbSave: legacy.thumbSave,
    thumbRead: legacy.thumbRead,
    thumbRemove: legacy.thumbRemove,
  };
}