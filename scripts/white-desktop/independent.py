"""Read a single CR-R4-R3-948F capture, independently of the driver and its verdict."""
import argparse
import base64
import hashlib
import json
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PACK = 'org.example.white-route'
STOCK = 'custom'
PAPER = 'kodak_2383'
VER = {'A': '1.0.0', 'B': '2.0.0'}
LIGHT = {'A': 'D55', 'B': 'D65'}
PAYLOAD = {
    'A': '7fc421c1698b5e5d40b140377a7179b3bb6b640fcd7daabccd4c7b3d9b667593',
    'B': 'a6a044c40c72481d135cde23d85fa73aadb0081d6b6d084ff01cb5ea7fb0d015',
}
W, H = 1104, 72
SIZE = W * H
SEQUENCES = ('A', 'B', 'AA', 'BB', 'ABA', 'BAB')
ARMS = ('base', 'effective', 'withdraw')
NEGATIVES = []


class Invalid(ValueError):
    pass


def require(test, where):
    if not test:
        raise Invalid(where)


def bad(name, fn):
    """Run the same validator against a deliberately damaged observation."""
    try:
        fn()
    except Invalid:
        NEGATIVES.append(name)
        return
    raise Invalid('accepted counterexample ' + name)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), 'duplicate JSON key')
    return data


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda value: require(False, 'nonfinite ' + value))


def lines(p):
    raw = p.read_bytes()
    require(raw.endswith(b'\n') and b'\0' not in raw, 'truncated ' + p.name)
    return raw.decode('utf-8').splitlines()


def one(items, what):
    rows = list(items)
    require(len(rows) == 1, f'{what} count {len(rows)}')
    return rows[0]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dims(data):
    require((data['width'], data['height']) == (W, H), 'native dimensions')


def read_tif(raw):
    """M output.cpp, classic little-endian chunky RGB16, uncompressed, no preview."""
    require(raw[:8] == b'II*\0\x08\0\0\0', 'TIFF header')
    n, = struct.unpack_from('<H', raw, 8)
    end = 10 + 12 * n
    require(0 < n < 128 and raw[end:end + 4] == bytes(4), 'TIFF page')
    tags = {}
    for pos in range(10, end, 12):
        tag, kind, count, offset = struct.unpack_from('<HHII', raw, pos)
        require(tag not in tags, 'TIFF duplicate')
        tags[tag] = (kind, count, offset, pos + 8)

    def values(tag):
        kind, count, pos, inline = tags[tag]
        require(kind in (3, 4) and 0 < count <= H, 'TIFF integers')
        if count * (2 if kind == 3 else 4) <= 4:
            pos = inline
        return struct.unpack_from('<' + str(count) + ('H' if kind == 3 else 'I'), raw, pos)

    for tag, value in ((256, W), (257, H), (259, 1), (262, 2), (274, 1), (277, 3), (284, 1)):
        require(values(tag) == (value,), f'TIFF tag {tag}')
    require(values(258) == (16, 16, 16) and not {317, 322, 323, 324, 325, 338, 339} & tags.keys(),
            'TIFF format')
    kind, size, start, _ = tags[34675]
    profile = raw[start:start + size]
    require(kind == 7 and size == len(profile) >= 128 and profile[36:40] == b'acsp'
            and profile[16:20] == b'RGB ', 'ICC profile')
    rows, = values(278)
    offsets, byte_counts = values(273), values(279)
    require(rows > 0 and len(offsets) == len(byte_counts) == (H + rows - 1) // rows, 'TIFF strips')
    after = start + size
    rgb = bytearray()
    for i, offset in enumerate(offsets):
        count = byte_counts[i]
        require(count == W * 6 * min(rows, H - rows * i) and offset >= after, 'TIFF strip bounds')
        after = offset + count
        rgb.extend(raw[offset:after])
    require(after == len(raw) and len(rgb) == SIZE * 6, 'TIFF truncation')
    return bytes(rgb), sha(profile)


def rgba(raw):
    require(len(raw) == SIZE * 8, 'RGBA16 length')
    # Keep both bytes of every channel. Alpha is checked independently.
    require(raw[6::8] == raw[7::8] == b'\xff' * SIZE, 'nonopaque frame')
    rgb = bytearray(SIZE * 6)
    for i in range(6):
        rgb[i::6] = raw[i::8]
    return bytes(rgb)


def diff(left, right):
    require(len(left) == len(right) == SIZE * 6, 'comparison shape')
    if left == right:
        return (0, None, 0)
    count, first, peak = 0, None, 0
    for i, (a, b) in enumerate(zip(memoryview(left).cast('H'), memoryview(right).cast('H'))):
        if a != b:
            if first is None:
                first = i
            peak = max(peak, abs(a - b))
            count += 1
    return count, first, peak


def exact(left, right):
    require(left == right, 'zero tolerance')


def ref(data, label):
    require(data['id'] == PACK and data['version'] == VER[label], 'version pin')


def recipe(sc, label):
    ref(sc['packs']['film'], label)
    p = sc['params']
    require(p['filmStock'] == STOCK and p['printStock'] == PAPER and not sc.get('noFilm')
            and sc.get('processVersion', 1) == 1 and p['filmSeed'] == 948
            and p['grainActive'] is False and p['glareActive'] is False
            and p['printGrainAmount'] == 0, 'recipe')


def wire(data):
    require(data['film_stock'] == STOCK and data['print_stock'] == PAPER
            and data['grain_seed'] == 948 and data['grain_active'] is False
            and data['glare_active'] is False and data['print_grain_amount'] == 0, 'wire params')


def check_install(folder, ui):
    a, b = [decode((folder / f'index-{name}.json').read_bytes()) for name in 'AB']
    exact((folder / 'index-A.json').read_bytes(), (folder / 'index-reject.json').read_bytes())
    reject = one((x for x in ui if x['event'] == 'reject'), 'negative install')
    require('already installed with different bytes' in reject['rejected'], 'wrong install refusal')
    roots = {}
    old = None
    for label, index in (('A', a), ('B', b)):
        version = VER[label]
        msg = one((x for x in ui if x['event'] == 'installed' and x['label'] == label), 'install')
        ref(msg['receipt'], label)
        ref(msg['stock']['pack'], label)
        if label == 'A':
            exact(msg['list'], reject['list'])
        root = msg['list']['root']
        record = one((x for x in msg['list']['packs'] if x['id'] == PACK), 'desktop list')
        require(record['active'] == version and not record.get('disabled'), 'active material')
        reg = index['packs'][PACK]
        require(reg['active'] == version and not reg.get('disabled'), 'active index')
        expected = [VER['A']] if label == 'A' else [VER['B'], VER['A']]
        require([x['version'] for x in reg['installed']] == expected, 'installed list')
        current = reg['installed'][0]
        exact(msg['receipt']['record'], current)
        if old is not None:
            exact(old, reg['installed'][1])
        old = current
        local = folder / 'Packs' / PACK / version
        manifest = (local / 'manifest.json').read_bytes()
        require(sha(manifest) == current['manifestSha256'], 'manifest digest')
        meta = decode(manifest)
        ref(meta, label)
        item = one(meta['files'], 'profile files')
        require(item['path'] == 'files/custom.json', 'profile path')
        payload = (local / 'files' / 'custom.json').read_bytes()
        require(item['sha256'] == PAYLOAD[label] == sha(payload) and item['size'] == len(payload),
                'payload digest')
        info = decode(payload)['info']
        require(info['stock'] == STOCK and info['reference_illuminant'] == LIGHT[label], 'illuminant')
        roots[label] = f'{root}/{PACK}/{version}/files'
    bad('A-as-B', lambda: ref(ui[1]['receipt'], 'B'))
    return roots


def pointer(text):
    return re.fullmatch(r'0x[0-9a-fA-F]+', text) and int(text, 16) > 0


def hit(old, now):
    require(old is not None and now == old, 'unbound LUT hit')


def cache(rows):
    """Reconstruct four-slot move-to-front ownership, including other stocks."""
    lru, identities, history = {}, set(), []
    for t, parts in rows:
        if parts[0] != 'lut':
            continue
        _, instance, stock, light, event, obj, digest, key = parts
        identities.add(instance)
        require(pointer(instance) and pointer(obj) and len(identities) == 1, 'cache identity')
        require(all(re.fullmatch('[a-fA-F0-9]{1,16}', s) for s in (digest, key)), 'LUT digest')
        old = lru.pop(key, None)
        if event == 'build':
            require(old is None and obj not in [r[0] for r in lru.values()], 'rebuild resident')
        else:
            require(event == 'hit', 'LUT event')
            hit(old, (obj, digest))
        lru[key] = (obj, digest)
        if len(lru) > 4:
            del lru[next(iter(lru))]
        if stock == STOCK:
            require(light in LIGHT.values(), 'LUT light')
            history.append((t, light, event, obj, digest, key))
    require(history, 'missing custom LUT')
    return history


class Trace:
    def __init__(self, file):
        self.pid = int(file.stem)
        self.rows = [(i, line.split('\t')) for i, line in enumerate(lines(file))]
        _, boot = one(((i, fields) for i, fields in self.rows if fields[0] == 'boot'), 'host boot')
        require(pointer(boot[1]) and boot[2] in ('0', '1'), 'boot')
        self.pool = boot[2] == '1'
        self.calls = {}
        self.gpu, self.loads, self.warm = [], [], {}
        for t, fields in self.rows:
            tag = fields[0]
            if tag == 'in':
                q = decode(fields[1])
                require(q['id'] not in self.calls, 'duplicate request')
                self.calls[q['id']] = dict(t=t, id=q['id'], method=q['method'], p=q['params'])
            elif tag == 'out':
                r = decode(fields[1])
                if 'ok' not in r:
                    require('event' in r, 'unknown async header')
                    continue
                req = self.calls[r['id']]
                require('end' not in req, 'duplicate response')
                req.update(end=t, ok=r['ok'], r=r.get('result'))
            elif tag == 'warm':
                num = int(fields[1])
                require(num not in self.warm and self.calls[num]['method'] == 'open', 'warm routing')
                self.warm[num] = (t, decode(fields[2]))
            elif tag == 'load':
                self.loads.append((t, fields[1]))
            elif tag == 'gpu':
                num = int(fields[1])
                require(self.pool and self.calls[num]['method'] == 'export_frame', 'GPU routing')
                self.gpu.append((t, num))
            else:
                require(tag in ('lut', 'boot'), 'unknown observation')
        self.history = cache(self.rows)
        hello = one(self.get('hello'), 'hello')['r']
        backend = hello['backend']
        require(hello['export_pipeline'] is self.pool and backend['api'] == 'vulkan'
                and backend['available'] and 'llvmpipe' in backend['device_name'].lower(), 'wrong host')
        self.device = backend['device_name'], backend['math_mode']
        require(not self.get('warm_up', success=False), 'explicit warm_up')
        self.bound = set()

    def get(self, method, success=True):
        found = [q for q in self.calls.values() if q['method'] == method]
        if success:
            require(all(q.get('ok') is True for q in found), method + ' failed or truncated')
        return found

    def target(self, q, root, label, start=None, end=None, entry=False):
        """Match the pinned request to profile load and setup in its *execution* interval."""
        p = q['p']
        require(p['profile_roots'] == [root], 'pinned root')
        start = q['t'] if start is None else start
        end = q['end'] if end is None else min(end, q['end'])
        require(q['t'] <= start < end <= q['end'], 'execution interval')
        loads = [(t, path) for t, path in self.loads if start < t < end]
        lookups = [r for r in self.history if start < r[0] < end]
        require(lookups and loads and all(path == root for _, path in loads), 'profile load')
        require(all(h[1] == LIGHT[label] and h[0] > loads[0][0] for h in lookups), 'loaded light')
        if q['method'] == 'open':
            r = q['r']
            require(r['full_resolution'] and r['timings_ms']['prefetch_hit'] is False, 'prefetch')
            tick, warm = self.warm[q['id']]
            require(warm['film_stock'] == STOCK and warm['print_stock'] == PAPER and
                    [s['name'] for s in warm['steps']] == ['profiles', 'pipeline', 'kernels'] and
                    all(s['ok'] is True for s in warm['steps']), 'warm-up steps')
            require(lookups[0][0] < tick < lookups[-1][0] and loads[0][0] < tick < loads[-1][0],
                    'preheat vs formal setup')
            require(lookups[-1][2] == 'hit' and lookups[0][3:] == lookups[-1][3:], 'preheat not retained')
        if not entry:
            require(not self.bound.intersection(h[0] for h in lookups), 'overlapping owners')
        self.bound.update(h[0] for h in lookups)
        return lookups[-1]


def verify_owner(meta, sid, p, r):
    require(meta['sid'] == sid == p['session'] and meta['generation'] == meta['current']
            == p['generation'] == r['generation'] and meta['traceId'] == p['trace_id'] == r['trace_id'],
            'stale frame')


def verify_pin(row, name, source):
    require(row['name'] == name, 'pin path')
    for key in ('sidecar', 'saved'):
        recipe(row[key], name[0])
    state = row['state']
    require(state['selection'] == source and state['engineSession'] and state['badge'] == 'full'
            and not state['developing'] and not state['redecoding'], 'pin state')
    dims(state['nativeSize'])
    dims(state['print'])
    require(state['print']['tier'] == 'full' and state['print']['format'] == 'rgba16'
            and state['print']['bytes'] == SIZE * 8, 'committed image')
    return state['engineSession']


def ui_records(folder, seq):
    ui = [decode(line) for line in lines(folder / 'ui.jsonl')]
    if seq == 'entry':
        expected = ['installed', 'reject', 'open', 'pin', 'open', 'pin', 'installed',
                    'open', 'pin', 'open', 'pin', 'open', 'pin', 'reselect']
    else:
        expected = ['open', 'pin', 'frame', 'export'] * len(seq) + (['pool'] if len(seq) > 1 else [])
    require([x['event'] for x in ui] == ['ready', *expected, 'done'], 'incomplete UI sequence')
    require(ui[0]['seq'] == seq and ui[0]['cfg']['enabled'] and ui[0]['cfg']['dataDir'], 'bridge')
    original_events(folder, ui)
    return ui



def original_events(folder, ui):
    """Read original stdout again. Do not trust filenames supplied by an event."""
    notes = []
    indices = []
    for line in lines(folder / 'desktop.log'):
        if line.startswith('R3NOTE '):
            event = decode(line[7:])
            if event['event'] == 'frame':
                name = event['file']
                require(name in ('0.rgba', '1.rgba', '2.rgba'), 'frame name')
                raw = base64.b64decode(event.pop('pixels'), validate=True)
                exact(raw, (folder / name).read_bytes())
            notes.append(event)
        if line.startswith('R3INDEX '):
            indices.append(decode(line[8:]))
    exact(notes, ui)
    labels = ['A', 'reject', 'B'] if folder.name == 'entry' else []
    exact(indices, [(folder / f'index-{name}.json').read_text() for name in labels])


def verify_build(root, arm):
    meta = decode((root / (arm + '.json')).read_bytes())
    base = decode((root / 'base.json').read_bytes())
    require(meta['m'] == '073a7ad7195c9939ae7f5f52f26ca4d997377149', 'M identity')
    require(meta['resources'] and meta['objects'] and meta['app'] == base['app']
            and meta['resources'] == base['resources'], 'build or resources')
    require(meta['objects'].keys() == base['objects'].keys(), 'object set')
    delta = [k for k in base['objects'] if base['objects'][k] != meta['objects'][k]]
    if arm == 'effective':
        require(len(delta) == 1 and delta[0].endswith('/setup_cache.cpp.o') and
                all(meta[k] != base[k] for k in ('host', 'plain', 'observed')), 'single intervention')
    else:
        exact(meta, base)
        expected = decode((root / 'observed.json').read_bytes())
        exact(meta['observed'], expected['engine/src/core/setup_cache.cpp'])
    tree = ET.parse(root / (arm + '.xml'))
    case = one(tree.iter('testcase'), 'CTest')
    require(case.get('name') == 'spk_core_setup' and case.get('status') == 'run'
            and not any(x.tag in ('failure', 'skipped', 'error') for x in case.iter()), 'CTest result')


class Study:
    def __init__(self, folder):
        self.folder = folder
        self.fixed, self.pids, self.samples = {}, set(), {}
        self.sources = {}

    def same(self, field, value):
        require(self.fixed.setdefault(field, value) == value, 'changed ' + field)

    def hosts(self, folder, ui, pooled=False):
        traces = [Trace(p) for p in folder.glob('*.trace')]
        require(len(traces) == 1 + int(pooled), 'host count')
        receipt = decode((folder / 'exit.json').read_bytes())
        require(receipt['code'] == 0 and 0 < receipt['seconds'] <= 190, 'desktop exit')
        limits = receipt['limits']
        require(0 < limits['peakHost'] < (4 << 30) and limits['minFree'] > (1 << 30)
                and limits['minDisk'] > (2 << 30) and limits['bytes'] <= (192 << 20), 'resources')
        for tr in traces:
            require(tr.pid > 0 and tr.pid not in self.pids, 'reused host')
            self.pids.add(tr.pid)
            self.same('device', tr.device)
        host = one((tr for tr in traces if not tr.pool), 'interactive host')
        ready = ui[0]['ready']['hello']
        require(ready['api'] == 'vulkan' and ready['device'] == host.device[0], 'bridge device')
        self.same('data root', ui[0]['cfg']['dataDir'])
        return host, one((tr for tr in traces if tr.pool), 'pipeline host') if pooled else None

    def entry(self):
        seeds = decode((self.folder / 'seed.json').read_bytes())
        images = [seeds[name + '.png'] for name in ('A', 'A2', 'B', 'B2')]
        require(len(set(images)) == 1 and len(images[0]) == 64, 'identical PNG inputs')
        folder = self.folder / 'entry'
        ui = ui_records(folder, 'entry')
        self.roots = check_install(folder, ui)
        for item in ui:
            if item['event'] == 'installed':
                require(item['receipt']['record']['sha256'] == seeds[item['label'] + '.zip'], 'archive digest')
        tr, _ = self.hosts(folder, ui)
        opened = tr.get('open')
        pins = [x for x in ui if x['event'] == 'pin']
        require(len(opened) == len(pins) == 5, 'entry opens')
        names = ['A', 'A2', 'B', 'B2', 'A']
        for i, name in enumerate(names):
            label = name[0]
            q = opened[i]
            path = q['p']['path']
            require(Path(path).name == name + '.png', 'input selection')
            exact(self.sources.setdefault(name, path), path)
            sid = verify_pin(pins[i], name, path)
            require(sid == q['r']['session'], 'entry session')
            if i < 4:
                updates = [a for a in tr.get('set_params') if a['p']['session'] == sid and
                           a['p']['delta'].get('film_stock') == STOCK]
                require(updates, 'no selected stock')
                q = updates[-1]
            wire(q['r']['params'])
            tr.target(q, self.roots[label], label, entry=True)
        recipe(ui[-2]['sidecar'], 'A')
        recipe(ui[-2]['saved'], 'A')
        require(ui[-2]['state']['selection'] == self.sources['A'], 'same-stock reselect')
        first = tr.history[0]
        require(first[1:3] == ('D55', 'build') and
                any(h[1:3] == ('D65', 'hit') and h[3:] == first[3:] for h in tr.history),
                'no cross-version residency')
        bad('wrong-owner', lambda: hit(first[3:5], ('0x0', first[4])))
        bad('wrong-table', lambda: hit(first[3:5], (first[3], 'x')))
        bad('wrong-root', lambda: tr.target(opened[-1], self.roots['B'], 'A'))
        print(f'entry: 5 opens, {len(tr.history)} custom lookups, old pin retained', flush=True)

    def tiff(self, folder, q, result, source, sid, subdir):
        p, r = q['p'], q['r']
        require(result['kind'] == 'written' and result['carriesEdits'] is True and not p['overwrite']
                and r['path'] == p['path'] == result['path'], 'not written')
        target = Path(r['path'])
        require(target.suffix.lower() in ('.tif', '.tiff') and target.parent.name == subdir
                and target.parent.parent.name == folder.name, 'wrong export destination')
        require(p['source_path'] == source and p['profile_roots'] == [self.roots[Path(source).name[0]]],
                'export input')
        require(p.get('session') == sid and ('source' in r['timings_ms']) == (sid is None),
                'private vs interactive session')
        require(p['format'] == 'tiff16' and p['long_edge'] == 0 and p['process_version'] == 1
                and p['tiff_compression'] == 'none' and not p.get('embed_preview')
                and p['color_space'] == r['color_space'] == 'sRGB' and not p.get('no_film')
                and not p.get('watermark') and type(r['print_cached']) is bool, 'TIFF recipe')
        wire(p['params'])
        self.same('export params', p['params'])
        self.same('export decode', p.get('decode'))
        dims(r)
        dims(result)
        raw = (folder / subdir / target.name).read_bytes()
        require(len(raw) == r['bytes'], 'TIFF file length')
        rgb, icc = read_tif(raw)
        self.same('export ICC', icc)
        if 'truncated-tiff' not in NEGATIVES:
            bad('truncated-tiff', lambda: read_tif(raw[:-1]))
        return rgb

    def preview(self, folder, tr, q, f, pin, export):
        i = f['i']
        require(f['file'] == f'{i}.rgba' and f['label'] == pin['name'][0], 'frame path')
        exact(f['sidecar'], pin['sidecar'])
        owner = f['owner']
        session = q['r']['session']
        view = one((x for x in tr.get('render_view', success=False)
                    if x['p'].get('trace_id') == owner['traceId']), 'committed trace')
        require(view['ok'] and q['end'] < view['t'] < view['end'] < export['t'], 'view order')
        p, r = view['p'], view['r']
        verify_owner(owner, session, p, r)
        state, image = f['state'], r['image']
        require(state['engineSession'] == session and state['badge'] == 'full'
                and state['selection'] == q['p']['path'] and state['imageVersion'] == pin['state']['imageVersion'],
                'selection or generation')
        dims(image)
        require(p['tier'] == r['tier'] == state['print']['tier'] == 'full'
                and p['format'] == image['format'] == state['print']['format'] == 'rgba16'
                and image['row_bytes'] == W * 8 and p['long_edge'] == 0 and image['processed']
                and p['process_version'] == r['process_version'] == 1
                and not p.get('viewport_roi') and not r.get('viewport_roi')
                and not p.get('no_film') and not p.get('export_intent')
                and p['display'] == 'srgb' and image['color_space'] == 'sRGB', 'wrong view')
        raw = (folder / f['file']).read_bytes()
        pixels = rgba(raw)
        if 'stale' not in NEGATIVES:
            bad('stale', lambda: verify_owner(dict(owner, current=-1), session, p, r))
            bad('live', lambda: dims(dict(image, width=1080)))
            bad('truncated-rgba', lambda: rgba(raw[:-2]))
            bad('one-code', lambda: exact(bytes([pixels[0] ^ 1]) + pixels[1:], pixels))
        return pixels

    def record(self, arm, seq, channel, i, label, table, rgb):
        key = (arm, seq, channel, i)
        require(key not in self.samples, 'repeated output')
        self.samples[key] = (label, table, rgb)

    def sequence(self, arm, seq):
        folder = self.folder / arm / seq
        ui = ui_records(folder, seq)
        host, pool = self.hosts(folder, ui, len(seq) > 1)
        opens, exports = host.get('open'), host.get('export_frame')
        require(len(opens) == len(exports) == len(seq) == len({q['r']['session'] for q in opens}),
                'interactive sessions')
        require(not host.gpu and len(host.warm) == len(seq), 'interactive calls')
        expected_pool, used = [], set()
        for i, label in enumerate(seq):
            action, pin, frame, out = ui[1 + 4*i:5 + 4*i]
            name = label + ('2' if label in seq[:i] and len(seq) == 2 else '')
            expected_pool.append(self.sources[label + ('2' if label in seq[:i] else '')])
            source = self.sources[name]
            sid = verify_pin(pin, name, source)
            require(action['name'] == name and not action['seed'] and frame['i'] == out['i'] == i
                    and action['prev'] < frame['state']['imageVersion'], 'UI frame order')
            q, ex = opens[i], exports[i]
            p, r = q['p'], q['r']
            require(p['path'] == source and sid == r['session']
                    and p['process_version'] == r['process_version'] == 1, 'session source')
            if i:
                require(exports[i - 1]['end'] < q['t'], 'export not drained')
            dims(r)
            wire(p['params'])
            wire(r['params'])
            self.same('open params', p['params'])
            self.same('open decode', p.get('decode'))
            self.same('applied params', r['params'])
            if i == 0:
                require(host.history[0][2] == 'build' and q['t'] < host.history[0][0], 'warm start')
            table = host.target(q, self.roots[label], label)
            print_rgb = self.preview(folder, host, q, frame, pin, ex)
            tif_rgb = self.tiff(folder, ex, out['result'], source, sid, f'out{i}')
            self.record(arm, seq, 'preview', i, label, table, print_rgb)
            self.record(arm, seq, 'current', i, label, table, tif_rgb)
            used.add(ex['r']['path'])
            # The host may rebuild for the requested output. Check all intervening uses.
            for tick, white, _, obj, digest, k in host.history:
                if q['t'] < tick < ex['end']:
                    require(white == LIGHT[label] and (obj, digest, k) == table[3:], 'editor table drift')
            for tick, path in host.loads:
                if q['t'] < tick < ex['end']:
                    require(path == self.roots[label], 'editor root drift')
        if pool:
            batch = ui[-2]
            require(batch['paths'] == expected_pool and batch['result']['workers'] == 2, 'pool lanes')
            jobs = pool.get('export_frame')
            items = batch['result']['items']
            require(len(jobs) == len(pool.gpu) == len(items) == len(seq)
                    and not pool.warm and not pool.get('open'), 'pipeline count')
            require({x['path'] for x in items} == set(expected_pool)
                    and {q['id'] for q in jobs} == {num for _, num in pool.gpu}, 'pipeline dispatch')
            require(pool.history[0][2] == 'build', 'pool not cold')
            actual = []
            for i, (start, num) in enumerate(pool.gpu):
                q = pool.calls[num]
                source = q['p']['source_path']
                label = Path(source).name[0]
                actual.append(source)
                outcome = one((x['outcome'] for x in items if x['path'] == source), 'pipeline output')
                end = pool.gpu[i + 1][0] if i + 1 < len(jobs) else q['end']
                table = pool.target(q, self.roots[label], label, start, end)
                rgb = self.tiff(folder, q, outcome, source, None, 'pool')
                self.record(arm, seq, 'pool', i, label, table, rgb)
                used.add(q['r']['path'])
            require(sorted(actual) == sorted(expected_pool) and len(pool.bound) == len(pool.history),
                    'pipeline coverage')
            print(f'{arm}/{seq} pipeline order:', [Path(x).stem for x in actual])
        require(len(used) == len(seq) * (2 if pool else 1), 'reused destination')

    def results(self, arms):
        qualified = []
        for channel in ('preview', 'current', 'pool'):
            cases = SEQUENCES[2:] if channel == 'pool' else SEQUENCES

            def sample(arm, seq, i):
                return self.samples[arm, seq, channel, i]

            cold = {x: sample('base', x * (2 if channel == 'pool' else 1), 0) for x in 'AB'}
            require(cold['A'][2] != cold['B'][2] and cold['A'][1][4] != cold['B'][1][4]
                    and cold['A'][1][5] == cold['B'][1][5], 'cold controls ' + channel)
            print(channel, 'cold A vs B', diff(cold['A'][2], cold['B'][2]))
            for label in 'AB':
                self.same('cold table ' + label, cold[label][1][4:])
            # A pipeline may execute in another order. Never use UI order as GPU order.
            ordered = True
            deviating = {arm: set() for arm in arms}
            for arm in arms:
                for seq in cases:
                    history = ''.join(sample(arm, seq, j)[0] for j in range(len(seq)))
                    if history != seq:
                        require(channel == 'pool', 'interactive order')
                        ordered = False
                    for j, label in enumerate(history):
                        _, table, rgb = sample(arm, seq, j)
                        previous = history[0]
                        origin = label if arm == 'effective' else previous
                        require(table[4] == cold[origin][1][4], 'table provenance')
                        if arm == 'effective':
                            self.same('intervention key ' + label, table[5])
                            require(table[5] != cold[label][1][5], 'missing intervention')
                        else:
                            exact(table[5], cold[origin][1][5])
                        delta = diff(rgb, cold[label][2])
                        if delta[0]:
                            require(origin != label and rgb != cold[previous][2], 'drift or old whole frame')
                            deviating[arm].add((seq, j))
                            print(arm, seq, j, channel, 'count/first/max', delta)
                        if arm == 'withdraw' and (channel != 'pool' or history ==
                            ''.join(sample('base', seq, k)[0] for k in range(len(seq)))):
                            exact(rgb, sample('base', seq, j)[2])
            if not ordered:
                print('pool: unmatched GPU order, no pooled ABA/BAB attribution')
                continue
            if deviating['base']:
                require(deviating['base'] == {('ABA', 1), ('BAB', 1)}, 'unpaired fault ' + channel)
                if 'withdraw' in arms:
                    require(deviating['withdraw'] == deviating['base'], 'withdrawal')
                qualified.append(channel)
            elif 'withdraw' in arms:
                require(not deviating['withdraw'], 'new withdrawal deviation')
            print(channel, 'different outputs', {name: len(v) for name, v in deviating.items()})
        require(qualified, 'no replicated route for intervention')
        if 'effective' in arms:
            require(self.fixed['intervention key A'] != self.fixed['intervention key B'], 'unsplit keys')
        print('matched routes:', qualified, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--entry', action='store_true')
    modes.add_argument('--base', action='store_true')
    opts = parser.parse_args()
    require(sys.byteorder == 'little', 'reader requires little endian')
    require(opts.root.is_dir() and not opts.root.is_symlink(), 'evidence directory')
    require(not any(p.is_symlink() for p in opts.root.rglob('*')), 'linked evidence')
    study = Study(opts.root)
    verify_build(opts.root, 'base')
    study.entry()
    if not opts.entry:
        arms = ARMS[:1] if opts.base else ARMS
        for arm in arms:
            verify_build(opts.root, arm)
            for seq in SEQUENCES:
                print('checking', arm, seq, flush=True)
                study.sequence(arm, seq)
        study.results(arms)
    stage = 'entry' if opts.entry else 'base' if opts.base else 'all'
    print('independent', stage, 'processes', len(study.pids), 'outputs', len(study.samples),
          'counterexamples rejected', NEGATIVES)


if __name__ == '__main__':
    main()
