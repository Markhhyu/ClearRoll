"""Read only generated evidence, never a product directory."""
import json
from pathlib import Path

import cv2
import numpy as np

from prepare import PACK, PAYLOAD, require, sha

SEQUENCES = ('A', 'B', 'AA', 'BB', 'ABA', 'BAB')
VERSION = {'A': '1.0.0', 'B': '2.0.0'}
LIGHT = {'A': 'D55', 'B': 'D65'}


def read(f):
    return json.loads(f.read_bytes())


def events(d):
    return [json.loads(x) for x in (d / 'ui.jsonl').read_text().splitlines()]


def traces(d):
    by_mode = {}
    for f in d.glob('*.trace'):
        rows = [s.split('\t') for s in f.read_text().splitlines()]
        require(rows[0][0] == 'boot' and rows[0][1] not in ('0', '(nil)'), 'engine')
        mode = rows[0][2]
        require(mode not in by_mode, 'host replacement')
        incoming, replies = {}, {}
        for row in rows:
            if row[0] in ('in', 'out'):
                msg = json.loads(row[1])
                if 'id' in msg:
                    if row[0] == 'in':
                        incoming[msg['id']] = msg
                    elif 'ok' in msg:
                        replies[msg['id']] = msg
        by_mode[mode] = (rows, incoming, replies)
    return by_mode


def calls(channel, method, trace=None):
    rows, incoming, replies = channel
    for i, call in incoming.items():
        if call['method'] == method and (trace is None or call['params'].get('trace_id') == trace):
            require(replies[i]['ok'] is True, method)
            yield i, call['params'], replies[i]['result']


def loaded(rows, label):
    end = '/' + PACK + '/' + VERSION[label] + '/files'
    require(any(r[0] == 'load' and r[1].endswith(end) for r in rows), 'no actual profile ' + label)


def tables(rows):
    return [r for r in rows if r[0] == 'lut' and r[2] == 'custom']


def entry(root):
    d = root / 'entry'
    require((d / 'index-A.json').read_bytes() == (d / 'index-reject.json').read_bytes(), 'bad install changed index')
    for label, version in VERSION.items():
        p = d / 'Packs' / PACK / version
        payload = (p / 'files/custom.json').read_bytes()
        manifest = p / 'manifest.json'
        index = read(d / ('index-' + label + '.json'))['packs'][PACK]
        rec = next(r for r in index['installed'] if r['version'] == version)
        require(index['active'] == version and sha(manifest.read_bytes()) == rec['manifestSha256']
                and sha(payload) == read(manifest)['files'][0]['sha256'] == PAYLOAD[label], 'pack digest')
    require([r['sidecar']['packs']['film']['version'] for r in events(d) if r['event'] == 'pin']
            == [VERSION[x] for x in 'AABBA'], 'pins')
    by_mode = traces(d)
    require(set(by_mode) == {'0'}, 'entry host')
    rows = by_mode['0'][0]
    for label in VERSION:
        loaded(rows, label)
    lut = tables(rows)
    require(lut and {t[3] for t in lut} == set(LIGHT.values()) and len({t[1] for t in lut}) == 1, 'entry cache')
    print('Entry passed', [(x[3], x[4], x[6]) for x in lut])


def image(folder, file):
    p = Path(file)
    require(p.name == file and p.suffix.lower() in ('.tif', '.tiff', '.rgba'), 'unexpected path')
    if p.suffix == '.rgba':
        a = np.fromfile(folder / p, '<u2').reshape(72, 1104, 4)[:, :, :3]
    else:
        bgr = cv2.imread(str(folder / p), cv2.IMREAD_UNCHANGED)
        require(bgr is not None and bgr.dtype == np.uint16 and bgr.shape == (72, 1104, 3), 'TIFF RGB16')
        a = bgr[:, :, ::-1]
    return np.ascontiguousarray(a)


def metrics(a, b):
    diff = np.abs(a.astype('int32') - b).flatten()
    pos = np.flatnonzero(diff)
    return dict(changed=len(pos), first=int(pos[0]) if len(pos) else None, peak=int(diff.max()))


def sequence(root, arm, seq):
    d = root / arm / seq
    ui = events(d)
    modes = traces(d)
    require(set(modes) == ({'0', '1'} if len(seq) > 1 else {'0'}), 'host modes')
    normal = modes['0']
    frames = [r for r in ui if r['event'] == 'frame']
    exports = [r for r in ui if r['event'] == 'export']
    opens = list(calls(normal, 'open'))
    writes = list(calls(normal, 'export_frame'))
    require(len(frames) == len(exports) == len(opens) == len(writes) == len(seq), 'cardinality')
    out = {'view': [], 'file': [], 'pool': []}
    for i, label in enumerate(seq):
        frame, result = frames[i], exports[i]['result']
        sid = frame['state']['engineSession']
        num, request, opened = opens[i]
        path = frame['state']['selection']
        require(opened['session'] == sid == frame['owner']['sid'] and opened['process_version'] == 1
                and request['path'] == path and request['profile_roots'][0].endswith('/'+VERSION[label]+'/files')
                and not opened['timings_ms']['prefetch_hit'], 'opening')
        require(any(r[0] == 'warm' and r[1] == str(num) and json.loads(r[2])['film_stock'] == 'custom'
                    for r in normal[0]), 'open warmup')
        loaded(normal[0], label)
        views = [(q, v) for _, q, v in calls(normal, 'render_view', frame['owner']['traceId'])]
        require(len(views) == 1, 'missing view')
        q, v = views[0]
        require(q['session'] == sid and q['tier'] == 'full' and q['generation'] == frame['owner']['generation']
                and not q.get('viewport_roi') and not q.get('export_intent') and q['format'] == 'rgba16'
                and q['trace_id'] == v['trace_id'] and frame['label'] == label, 'view')
        _, job, saved = writes[i]
        require(job.get('session') == sid and job['source_path'] == path and saved['path'] == result['path']
                and job['profile_roots'] == request['profile_roots'], 'interactive job')
        out['view'].append((label, image(d, frame['file']), None))
        out['file'].append((label, image(d / ('out'+str(i)), Path(result['path']).name), saved.get('print_cached')))
    if '1' in modes:
        pool = modes['1']
        jobs = {str(n): (q, v) for n, q, v in calls(pool, 'export_frame')}
        order = [r[1] for r in pool[0] if r[0] == 'gpu']
        require(len(jobs) == len(order) == len(seq) and set(jobs) == set(order), 'pool order')
        for n in order:
            q, v = jobs[n]
            label = Path(q['source_path']).name[0]
            require(not q.get('session') and q['profile_roots'][0].endswith('/'+VERSION[label]+'/files'), 'pool job')
            loaded(pool[0], label)
            out['pool'].append((label, image(d / 'pool', Path(v['path']).name), v.get('print_cached')))
        require(sorted(x[0] for x in out['pool']) == sorted(seq), 'pool population')
    return modes, out


def analyse(root, arm, seq):
    modes, outputs = sequence(root, arm, seq)
    results = []
    for key, items in outputs.items():
        if not items:
            continue
        lut = tables(modes['1' if key == 'pool' else '0'][0])
        order = ''.join(v[0] for v in items)
        require(lut and lut[0][4] == 'build' and lut[0][3] == LIGHT[order[0]], 'first LUT')
        for i, (label, pixels, cached) in enumerate(items):
            ref = label * (2 if key == 'pool' else 1)
            cold = sequence(root, 'base', ref)[1][key][0][1]
            delta = metrics(pixels, cold)
            if label == 'B' and seq == ref and not i:
                other = sequence(root, 'base', ref.replace('B', 'A'))[1][key][0][1]
                require(metrics(other, cold)['changed'] > 0, 'indistinguishable cold controls')
            cross = label != order[0]
            if cross:
                old = sequence(root, 'base', ref.replace(label, order[0]))[1][key][0][1]
                require(not np.array_equal(old, pixels), 'entire previous frame')
                if delta['changed'] and arm != 'effective':
                    require(any(t[3] == LIGHT[label] and t[4] == 'hit' and t[1] == lut[0][1]
                                and t[5:] == lut[0][5:] for t in lut), 'unattributed change')
            if not cross or arm == 'effective':
                require(delta['changed'] == 0, 'cold/same/return or corrected mismatch')
            if arm == 'withdraw':
                base = sequence(root, 'base', seq)[1][key]
                if order == ''.join(v[0] for v in base):
                    require(np.array_equal(pixels, base[i][1]), 'withdrawal mismatch')
            results.append(dict(arm=arm, seq=seq, order=order, i=i, route=key, target=label,
                                print_cached=cached, rgb=sha(pixels.tobytes()), **delta))
    return results


def compare(root):
    return [r for arm in ['base', 'effective', 'withdraw'] for seq in SEQUENCES for r in analyse(root, arm, seq)]
