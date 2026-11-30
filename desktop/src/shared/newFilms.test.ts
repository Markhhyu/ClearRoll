// The three Fujifilm colour negatives added in 1.13.3 must be visible to the
// stock picker, pair with their target paper, and offer 135/120.
import { describe, expect, it } from 'vitest';
import stockData from '../../../modern_UI/Spektrafilm/Spektrafilm/Resources/StockCatalog.json';
import { StockCatalog } from './stocks';
import { FILM_PARAMS_DEFAULT, pickedFilmParams } from './params';

const catalog = new StockCatalog(stockData.stocks);
const IDS = ['fujifilm_pro_160s', 'fujifilm_pro_800z', 'fujifilm_reala_ace'];

describe('1.13.3 Fujifilm colour negatives', () => {
  it('are in the catalog as still colour negative films with both gauges', () => {
    for (const id of IDS) {
      const stock = catalog.stock(id);
      expect(stock, id).toBeDefined();
      expect(stock!.stage).toBe('filming');
      expect(stock!.use).toBe('still');
      expect(stock!.type).toBe('negative');
      expect(stock!.targetPrint).toBe('fujifilm_crystal_archive_typeii');
      expect(stock!.formats).toEqual(['135', '120']);
      expect(catalog.canPrint(id, 'fujifilm_crystal_archive_typeii')).toBe(true);
    }
  });
  it('switch the paper to their target when picked', () => {
    for (const id of IDS) {
      const p = pickedFilmParams({ ...FILM_PARAMS_DEFAULT, printStock: 'kodak_supra_endura' }, id, catalog);
      expect(p.filmStock).toBe(id);
      expect(p.printStock).toBe('fujifilm_crystal_archive_typeii');
    }
  });
});