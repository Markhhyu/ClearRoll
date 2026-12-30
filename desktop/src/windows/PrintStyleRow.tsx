import type { PrintReview } from '@shared/printStyle';
import { jsonEqual } from '@shared/params';
import type { PackRef } from '@shared/sidecar';
import type { StockCatalog } from '@shared/stocks';
import { t } from '../i18n';

function ev(n: number) {
  const value = Number(n.toFixed(2)) === n ? n.toFixed(2) : String(n);
  return (n > 0 ? '+' : '') + value + ' EV';
}

function Stock({ material, catalog }: { material: { id: string; pack?: PackRef }; catalog: StockCatalog }) {
  const { id, pack } = material;
  const name = catalog.stock(id)?.name ?? id;
  return <div className="flow-stock">
    {name}
    <small>{name === id ? '' : id + ' · '}{pack ? pack.id + ' ' + pack.version : t('flow.printBuiltIn')}</small>
  </div>;
}

export function PrintStyleRow({ comparison, catalog, label, path }: {
  comparison: PrintReview; catalog: StockCatalog; label: string; path: string;
}) {
  const problem = 'issue' in comparison;
  const same = !problem && jsonEqual(comparison.before, comparison.after);
  return <li className="flow-print-row" data-testid="flow-preview-row" data-path={path}
    data-result={problem ? 'unavailable' : same ? 'same' : 'print'}
    data-print-issue={problem ? comparison.issue : undefined}>
    <div className="flow-print-head">
      <strong title={path}>{label}</strong>
      {!problem && <span>PV{comparison.version} · {t(same ? 'flow.printSame' : 'flow.printDiff')}</span>}
    </div>
    {problem ? <p>{t(`flow.printIssue.${comparison.issue}`)}</p> : <>
      <table aria-label={label}>
        <thead><tr><th /><th scope="col">{t('flow.printNow')}</th><th scope="col">{t('flow.printNext')}</th></tr></thead>
        <tbody>
          {(['film', 'paper', 'stops'] as const).map(field => {
            const before = comparison.before[field], after = comparison.after[field];
            return <tr key={field} data-field={field} data-changed={!jsonEqual(before, after)}>
              <th scope="row">{t(field === 'film' ? 'flow.printFilm' : field === 'paper' ? 'flow.printPaper' : 'flow.printLight')}</th>
              <td>{typeof before === 'number' ? ev(before) : <Stock material={before} catalog={catalog} />}</td>
              <td>{typeof after === 'number' ? ev(after) : <Stock material={after} catalog={catalog} />}</td>
            </tr>;
          })}
        </tbody>
      </table>
      <p data-testid="flow-print-kept">{t('flow.printKept', { base: ev(comparison.kept.baseline),
        comp: ev(comparison.kept.compensation), post: ev(comparison.kept.exposure), temp: comparison.kept.temperature })}</p>
      <p>{t('flow.printOther')}</p>
    </>}
  </li>;
}
