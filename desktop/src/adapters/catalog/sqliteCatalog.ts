// sqliteCatalog.ts — the catalogue in SQLite, with the JSON store as the
// migration path and the browser fallback.
//
// On the desktop the first load finds an empty database, reads the legacy
// `catalog.json`, writes it into SQLite and continues. After that every save is
// one transaction via `catalog_db_save`; thumbnails stay platform commands.

import { invoke } from '@tauri-apps/api/core';
import { decodeCatalog, encodeCatalog, type Catalog } from '@shared/catalog';
import { inTauri } from '../../host/transport';
import { createPlatformCatalogPort, type CatalogPort } from '../../ports/catalog';

export function createSqliteCatalogPort(): CatalogPort {
  const legacy = createPlatformCatalogPort();
  return {
    async load() {
      if (!inTauri()) return legacy.load();
      try {
        const document = await invoke<unknown>('catalog_db_load');
        if (document) return decodeCatalog(document);
      } catch {
        // An older shell without the command falls through to the JSON store.
      }
      const migrated = await legacy.load();
      if (migrated.entries.length) {
        await invoke('catalog_db_save', { catalog: encodeCatalog(migrated) }).catch(() => undefined);
      }
      return migrated;
    },
    async save(catalog: Catalog) {
      if (!inTauri()) return legacy.save(catalog);
      await invoke('catalog_db_save', { catalog: encodeCatalog(catalog) });
    },
    thumbSave: legacy.thumbSave,
    thumbRead: legacy.thumbRead,
    thumbRemove: legacy.thumbRemove,
  };
}