"""Read one sealed R3 archive offline. A stopped job is never a completed experiment."""
import argparse
import hashlib
from pathlib import Path
import re

from independent import ARMS, SEQUENCES, SIZE, decode, exact, lines, require, sha

BATCHES = {
    '52481339145': dict(head='46d9d3d33f4d6bd33e4780e2497d6e17921cfc93',
                        product='073a7ad7195c9939ae7f5f52f26ca4d997377149',
                        manifest='37880b9bbc64509eb5f087810051c4cc09ce742e9b4f43aef2c289ad7503706c',
                        missing=['entry/Packs/.lock']),
    '52485310599': dict(head='2e6df20f73200d8f8cbade1245b14758f52a6f22',
                        product='073a7ad7195c9939ae7f5f52f26ca4d997377149',
                        manifest='73fe2669f28ed35c135b501b6a8c4b0e1a912072ab0486c3fe72f00b3daf942f',
                        missing=[]),
}
DOCS = Path(__file__).resolve().parents[2] / 'docs/imaging-next'


def verify_folder(folder, run):
    expected = BATCHES[run]
    require(folder.is_dir() and not folder.is_symlink(), 'unpacked archive required')
    files = {}
    for p in folder.rglob('*'):
        require(not p.is_symlink(), 'links forbidden')
        if p.is_file():
            files[p.relative_to(folder).as_posix()] = p
    inventory = files.pop('SHA256SUMS').read_bytes()
    exact(sha(inventory), expected['manifest'])
    declared = {}
    for line in inventory.decode().splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  \./(.+)', line)
        require(match is not None and match[2] not in declared, 'malformed manifest')
        declared[match[2]] = match[1]
    missing = sorted(declared.keys() - files.keys())
    exact(missing, expected['missing'])
    for name in missing:
        require(name == 'entry/Packs/.lock' and declared[name] == sha(b''), 'missing evidence')
    require(files.keys() <= declared.keys(), 'unlisted evidence')
    for name, p in files.items():
        with p.open('rb') as f:
            require(hashlib.file_digest(f, 'sha256').hexdigest() == declared[name], 'mismatch ' + name)
    exact(files['candidate'].read_text().strip(), expected['head'])
    exact(files['product'].read_text().strip(), expected['product'])
    print(run, 'verified original files', len(files), 'omitted empty locks', len(missing))
    return files


def collect(folder):
    """Recompute only the two recorded arms. No launch, repair or extrapolation."""
    import score
    require(not (folder / 'withdraw').exists() and not (folder / 'comparison.json').exists(), 'unexpected capture')
    stop = decode((folder / 'stop.json').read_bytes())
    exact(stop['error'], 'withdrawal drift')
    exact(stop['last'], 'effective/BAB/checked')
    progress = [decode(s)['passed'] for s in lines(folder / 'progress.jsonl')]
    expected = ['base/build', 'admission/entry/closed', 'independent/entry']
    rows = []
    for arm in ARMS[:2]:
        if arm == 'effective':
            expected.extend(['independent/base', 'effective/build'])
        for seq in SEQUENCES:
            expected.extend([f'{arm}/{seq}/closed', f'{arm}/{seq}/checked'])
            rows.extend(score.analyse(folder, arm, seq))
    exact(progress, expected)
    builds = {}
    base = decode((folder / 'base.json').read_bytes())
    for arm in ARMS:
        meta = decode((folder / (arm + '.json')).read_bytes())
        exact(meta.keys(), base.keys())
        exact(meta['objects'].keys(), base['objects'].keys())
        exact(meta['resources'], base['resources'])
        delta = [k for k, v in meta['objects'].items() if v != base['objects'][k]]
        exact(delta, [] if arm == 'base' else [OBJECT])
        if arm == 'withdraw':
            for k in base.keys() - {'objects'}:
                exact(base[k], meta[k])
        builds[arm] = {k: meta[k] for k in ('app', 'host', 'dump', 'plain', 'observed')}
        builds[arm]['object'] = meta['objects'][OBJECT]
    return dict(run='52485310599', **BATCHES['52485310599'], last=stop['last'], error=stop['error'],
                complete=False, withdrawal_outputs=0, limits=stop['limits'], resources=len(base['resources']),
                objects=len(base['objects']), differing_object=OBJECT, builds=builds, recorded=rows)


OBJECT = 'engine/CMakeFiles/spektralab_core.dir/src/core/setup_cache.cpp.o'


def check_summary(data):
    """Receipt validation does not establish unrecorded withdrawal behavior."""
    report = decode(data)
    exact(report['run'], '52485310599')
    for k, v in BATCHES[report['run']].items():
        exact(report[k], v)
    require(report['complete'] is False and report['withdrawal_outputs'] == 0, 'withdrawal invented')
    exact((report['last'], report['error']), ('effective/BAB/checked', 'withdrawal drift'))
    exact(report['differing_object'], OBJECT)
    b, e, w = [report['builds'][arm] for arm in ARMS]
    exact({k for k in b if b[k] != w[k]}, {'object'})
    require(e['host'] != b['host'] and e['app'] == b['app'] and len({x['object'] for x in (b, e, w)}) == 3,
            'intervention identity')
    rows = report['recorded']
    expected = [(arm, seq, route, i) for arm in ARMS[:2] for seq in SEQUENCES
                for route in ('view', 'file') for i in range(len(seq))]
    exact([(r['arm'], r['seq'], r['route'], r['i']) for r in rows], expected)
    cold = {(r['route'], r['seq']): r['rgb'] for r in rows if r['arm'] == 'base' and len(r['seq']) == 1}
    for route in ('view', 'file'):
        require(cold[route, 'A'] != cold[route, 'B'], 'cold controls')
    for row in rows:
        arm, seq, route, i = row['arm'], row['seq'], row['route'], row['i']
        target = seq[i]
        exact((row['order'], row['target']), (seq, target))
        require(re.fullmatch('[a-f0-9]{64}', row['rgb']), 'RGB16 digest')
        require(row['print_cached'] is None if route == 'view' else type(row['print_cached']) is bool, 'cache flag')
        if arm == 'base' and seq in ('ABA', 'BAB') and i == 1:
            require(0 < row['changed'] <= SIZE * 3 and 0 <= row['first'] < SIZE * 3 and
                    0 < row['peak'] <= 65535 and row['rgb'] not in (cold[route, 'A'], cold[route, 'B']),
                    'missing deviation or stale frame')
            print(seq, route, row['changed'], row['first'], row['peak'])
        else:
            exact((row['changed'], row['first'], row['peak'], row['rgb']), (0, None, 0, cold[route, target]))
    print('retained receipt checked:', len(rows), 'recorded outputs, withdrawal blocked')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('run', nargs='?', choices=BATCHES)
    parser.add_argument('folder', nargs='?', type=Path)
    parser.add_argument('--emit', type=Path, help='create one new receipt outside the evidence directory')
    opts = parser.parse_args()
    receipt = DOCS / 'M-WHITE-R4.json'
    if opts.emit is not None and (opts.run != '52485310599' or opts.folder is None):
        parser.error('only the restart has a partial comparison')
    if opts.run is None:
        data = receipt.read_bytes()
        exact(sha(data), 'f9ecf3b09793bb07c4b7e0e31cfbbf26aae758d354070a6a67a9b4ec1c034488')
        exact(sha((DOCS / 'M-WHITE-R4.audit.txt').read_bytes()),
              '49f357b5eee8f5802786f6d52d32dfd08c6950901c5fed217d163d427fde01db')
        check_summary(data)
    elif opts.folder is None:
        parser.error('pass one unpacked directory for the selected run')
    else:
        verify_folder(opts.folder, opts.run)
        if opts.run == '52485310599':
            import json
            data = (json.dumps(collect(opts.folder), indent=2) + '\n').encode()
            check_summary(data)
            if opts.emit is not None:
                require(not opts.emit.resolve().is_relative_to(opts.folder.resolve()), 'output inside archive')
                with opts.emit.open('xb') as f:
                    f.write(data)
            else:
                exact(data, receipt.read_bytes())
                print('report checked against the stopped original archive')
        else:
            from independent import check_stopped_manifest
            check_stopped_manifest(opts.folder)
