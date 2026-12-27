import type { SettingsClip } from '@shared/clipboard';
import type { PackRef } from '@shared/sidecar';
import { loadCatalog, type StockCatalog } from '@shared/stocks';
import { packPort } from '../ports/packs';

const same = (a: PackRef, b: PackRef) => a.id === b.id && a.version === b.version;

// Resolve only selected dependencies. Never substitute the currently active
// version for an unavailable pin, or activate a legacy LUT dependency.
export function checkMaterials(clip: SettingsClip, catalog?: StockCatalog): Promise<boolean> | undefined {
  const { groups, settings: s } = clip;
  const checks: Promise<boolean>[] = [];
  if (groups.includes('filmAndPaper')) {
    let builtin: Promise<StockCatalog> | undefined;
    for (const kind of ['film', 'print'] as const) {
      const pin = s.packs?.[kind];
      const id = kind === 'film' ? s.params.filmStock : s.params.printStock;
      const stage = kind === 'film' ? 'filming' : 'printing';
      if (pin) {
        checks.push(packPort().profileRoots([pin], { stock: id, stage }).then(([root]) => !!root));
      } else {
        const available = (c: StockCatalog) => c.stocks.some(item => item.id === id && item.stage === stage && !item.pack);
        if (!catalog || !available(catalog)) checks.push((builtin ??= loadCatalog()).then(available));
      }
    }
  }
  const lut = s.adjustments.lookLut;
  if (groups.includes('postGrade') && lut && s.processVersion === 2) {
    checks.push(packPort().lut(lut).then(item => same(item, lut)));
  }
  const border = s.packs?.border;
  if (groups.includes('framing') && border) {
    checks.push(packPort().borders().then(items => items.some(item => same(item.pack, border))));
  }
  return checks.length ? Promise.all(checks).then(values => values.every(Boolean)) : undefined;
}
