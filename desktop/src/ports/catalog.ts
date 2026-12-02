// catalog.ts — the catalogue's storage port.
//
// The library model lives in @shared/catalog; this port is only persistence:
// one JSON document plus one cached JPEG per photograph. The platform-backed
// default is what ships today; W4 swaps in a SQLite adapter behind the same
// five methods without touching state/library.ts.

import { CATALOG_STORE_AREA, CATALOG_STORE_NAME, decodeCatalog, encodeCatalog, type Catalog } from '@shared/catalog';
import { platform } from '../platform';

export interface CatalogPort {
  /** A saved catalogue, or the empty one when nothing was stored yet. */
  load(): Promise<Catalog>;
  save(catalog: Catalog): Promise<void>;
  thumbSave(image: string, data: Uint8Array): Promise<string>;
  thumbRead(image: string): Promise<string | null>;
  thumbRemove(image: string): Promise<void>;
}

export function createPlatformCatalogPort(): CatalogPort {
  return {
    async load() {
      return decodeCatalog(await platform().storeRead(CATALOG_STORE_AREA, CATALOG_STORE_NAME).catch(() => null));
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
