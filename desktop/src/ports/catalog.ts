import type { ContentStatus, OutputRef } from '@shared/outputIdentity';
// catalog.ts — the catalogue's storage port.
//
// The library model lives in @shared/catalog; this port is only persistence:
// an entry query, the catalogue document, and one cached JPEG per photograph.
// The desktop adapter uses SQLite; the browser preserves its JSON fallback.

import { CATALOG_STORE_AREA, CATALOG_STORE_NAME, decodeCatalog, encodeCatalog, folderContains, matchesCatalogMetadata, type Catalog, type CatalogEntry, type ColorLabel, type Flag, type Rating } from '@shared/catalog';
import { platform } from '../platform';

export interface CatalogQuery {
  folder?: string;
  ratingMin?: Rating;
  flag?: Flag;
  label?: ColorLabel;
  editedOnly?: boolean;
  collectionId?: string;
  lens?: string;
  iso?: number;
  filmStock?: string;
  /** The preceding page's cursor, with the same filters. */
  after?: string;
  /** Default 200; range 1–1000. */
  limit?: number;
}

export interface CatalogPage {
  entries: CatalogEntry[];
  nextCursor: string | null;
}

export interface CatalogPort {
  /** True only after a native SQLite catalogue was successfully loaded/saved. */
  supportsNativeQuery?(): boolean;
  /** Page through saved entries in stable path order without loading the library state. */
  query(query: CatalogQuery): Promise<CatalogPage>;
  /** During explicit review, read the existing database without fallback or migration. */
  load(mode?: 'existing'): Promise<Catalog>;
  save(catalog: Catalog): Promise<void>;
  agentRevision?(): Promise<number>;
  pendingOutputStatus?(files: OutputRef[]): Promise<ContentStatus[]>;
  outputStatus?(projectId: string, files: OutputRef[]): Promise<ContentStatus[]>;
  /** Persist only modified/inserted entries when native SQLite storage is active. */
  upsertEntries?(entries: readonly CatalogEntry[], updatedAt: number, revision?: number): Promise<void>;
  /** Delete only removed entry paths when native SQLite storage is active. */
  deleteEntries?(paths: readonly string[], updatedAt: number, revision?: number): Promise<void>;
  thumbSave(image: string, data: Uint8Array): Promise<string>;
  thumbRead(image: string): Promise<string | null>;
  thumbRemove(image: string): Promise<void>;
}

export function createPlatformCatalogPort(): CatalogPort {
  const load = async () => decodeCatalog(await platform().storeRead(CATALOG_STORE_AREA, CATALOG_STORE_NAME).catch(() => null));
  return {
    load,
    async query(q) {
      const limit = q.limit ?? 200;
      if (!Number.isInteger(limit) || limit < 1 || limit > 1000) throw new RangeError('catalog query limit must be 1–1000');
      if (q.ratingMin !== undefined && (!Number.isInteger(q.ratingMin) || q.ratingMin < 0 || q.ratingMin > 5))
        throw new RangeError('catalog rating must be 0–5');
      const catalog = await load();
      const collection = q.collectionId === undefined ? null
        : new Set(catalog.collections.find((item) => item.id === q.collectionId)?.paths);
      const rows = catalog.entries
        .filter((entry) => entry.path > (q.after ?? '') && (q.folder === undefined || folderContains(q.folder, entry.folder))
          && entry.rating >= (q.ratingMin ?? 0) && (q.flag === undefined || entry.flag === q.flag)
          && (q.label === undefined || entry.label === q.label) && (!q.editedOnly || entry.edited)
          && matchesCatalogMetadata(entry, q)
          && (!collection || collection.has(entry.path.toLowerCase())))
        .sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0);
      const entries = rows.slice(0, limit);
      return { entries, nextCursor: rows.length > limit ? entries[limit - 1]!.path : null };
    },
    save: (catalog) => platform().storeWrite(CATALOG_STORE_AREA, CATALOG_STORE_NAME, encodeCatalog(catalog)),
    thumbSave: (image, data) => platform().catalogThumbSave(image, data),
    thumbRead: (image) => platform().catalogThumbRead(image),
    thumbRemove: (image) => platform().catalogThumbRemove(image),
  };
}

let installed: CatalogPort | null = null;

export function installCatalogPort(port: CatalogPort): void {
  installed = port;
}

export function catalogPort(): CatalogPort {
  return installed ?? createPlatformCatalogPort();
}
