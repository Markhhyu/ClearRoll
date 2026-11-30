#!/usr/bin/env python3
"""Static checks for the 1.13.3 Fujifilm product profiles.

Run from the repository root: python engine/tests/catalog_profile_checks.py
No GPU, no host and no third-party packages; this is the guard that catches a
profile that was copied without its catalog/neutral-filter row.
"""
from __future__ import annotations
import json, math, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRODUCT = ROOT / 'engine/resources_product/profiles'
CATALOG = ROOT / 'modern_UI/Spektrafilm/Spektrafilm/Resources/StockCatalog.json'
FILTERS = ROOT / 'engine/resources/neutral_print_filters.json'
IDS = ('fujifilm_pro_160s', 'fujifilm_pro_800z', 'fujifilm_reala_ace')

def fail(message):
    print('FAIL:', message); return 1

def finite_matrix(value, rows, cols):
    if not isinstance(value, list) or len(value) != rows: return False
    # NaN/None is the profile's spelling of "no measurement" (the engine turns
    # null into NaN and neutralises it outside the pixel loop).  A string or a
    # missing cell is still an error.
    return all(isinstance(r, list) and len(r) == cols and all(v is None or (isinstance(v, (int, float)) and (math.isfinite(v) or math.isnan(v))) for v in r) for r in value)

def main():
    errors = 0
    catalog = json.loads(CATALOG.read_text(encoding='utf-8'))['stocks']
    by_id = {s['id']: s for s in catalog}
    filters = json.loads(FILTERS.read_text(encoding='utf-8'))
    print_portfolios = {p: v.get('TH-KG3', {}) for p, v in filters.items()}
    for stock in IDS:
        path = PRODUCT / f'{stock}.json'
        if not path.exists(): errors += fail(f'{stock}: missing profile'); continue
        p = json.loads(path.read_text(encoding='utf-8'))
        info, data = p.get('info', {}), p.get('data', {})
        if info.get('stock') != stock: errors += fail(f'{stock}: info.stock {info.get("stock")!r}')
        if info.get('type') != 'negative' or info.get('stage') != 'filming' or info.get('use') != 'still': errors += fail(f'{stock}: info polarity/stage/use')
        if info.get('target_print') not in filters: errors += fail(f'{stock}: target_print missing from neutral DB')
        if len(data.get('wavelengths', [])) != 81: errors += fail(f'{stock}: wavelengths != 81')
        if not finite_matrix(data.get('log_sensitivity'), 81, 3): errors += fail(f'{stock}: log_sensitivity not 81x3 finite')
        if not finite_matrix(data.get('channel_density'), 81, 3): errors += fail(f'{stock}: channel_density not 81x3 finite')
        if not finite_matrix(data.get('density_curves'), 256, 3): errors += fail(f'{stock}: density_curves not 256x3 finite')
        if len(data.get('base_density', [])) != 81: errors += fail(f'{stock}: base_density != 81')
        if len(data.get('midscale_neutral_density', [])) != 81: errors += fail(f'{stock}: midscale != 81')
        if not isinstance(data.get('density_curves_layers', None), list) or len(data['density_curves_layers']) != 256: errors += fail(f'{stock}: density_curves_layers missing/not 256 rows')
        c = by_id.get(stock)
        if c is None: errors += fail(f'{stock}: missing from StockCatalog'); continue
        if c.get('targetPrint') != info.get('target_print'): errors += fail(f'{stock}: catalog targetPrint mismatch')
        if c.get('formats') != ['135', '120']: errors += fail(f'{stock}: catalog formats != 135/120')
        for paper, rows in print_portfolios.items():
            row = rows.get(stock)
            if row is None: errors += fail(f'{stock}: no neutral filter for {paper}'); continue
            if not (isinstance(row, list) and len(row) == 3 and all(isinstance(v, (int, float)) for v in row)): errors += fail(f'{stock}/{paper}: filter row malformed')
    for paper, rows in print_portfolios.items():
        for film, row in rows.items():
            if film not in by_id: errors += fail(f'{paper}/{film}: filter row for a film absent from catalog')
    if errors: return 1
    print(f'OK: {len(IDS)} product profiles, catalog and {len(print_portfolios)} print filter packs consistent')
    return 0

if __name__ == '__main__': sys.exit(main())
