"""Offline review of the interrupted 52485310599 capture only. Never a completion gate."""
import argparse
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from independent import (LIGHT, NEGATIVES, SEQUENCES, Study, Trace, bad, decode, diff,
                         exact, lines, one, require, sha, verify_build)

MANIFEST = '73fe2669f28ed35c135b501b6a8c4b0e1a912072ab0486c3fe72f00b3daf942f'
CANDIDATE = '2e6df20f73200d8f8cbade1245b14758f52a6f22'
PRODUCT = '073a7ad7195c9939ae7f5f52f26ca4d997377149'
SETUP = 'engine/CMakeFiles/spektralab_core.dir/src/core/setup_cache.cpp.o'
OBSERVED_ARMS = ('base', 'effective')
OUTPUTS = ('preview', 'current')


def sealed(root):
    require(sys.byteorder == 'little' and root.is_dir() and not root.is_symlink(), 'root')
    files = {}
    for p in root.rglob('*'):
        require(not p.is_symlink(), 'linked evidence')
        if p.is_file():
            files[p.relative_to(root).as_posix()] = p
    manifest = files.pop('SHA256SUMS')
    exact(sha(manifest.read_bytes()), MANIFEST)
    declared = {}
    for line in lines(manifest):
        digest, name = line.split('  ./', 1)
        require(name not in declared, 'duplicate record')
        declared[name] = digest
    exact(files.keys(), declared.keys())
    exact(len(files), 140)
    for name, p in files.items():
        exact(sha(p.read_bytes()), declared[name])
    exact(files['candidate'].read_text().strip(), CANDIDATE)
    exact(files['product'].read_text().strip(), PRODUCT)
    require('PHYSICAL_DEVICE_TYPE_CPU' in files['device'].read_text(), 'device')
    require(not any((root / x).exists() for x in ('withdraw', 'audit-all.txt', 'comparison.json')),
            'unexpected terminal evidence')
    print('52485310599 stopped. Sealed files', len(files), 'manifest', MANIFEST)


def terminal(stop, progress):
    expected = ['base/build', 'admission/entry/closed', 'independent/entry']
    for arm in OBSERVED_ARMS:
        if arm == 'effective':
            expected.extend(['independent/base', 'effective/build'])
        for seq in SEQUENCES:
            expected.extend([f'{arm}/{seq}/closed', f'{arm}/{seq}/checked'])
    exact([x['passed'] for x in progress], expected)
    exact(stop['last'], expected[-1])
    exact(stop['limits'], progress[-1]['limits'])
    require(stop['error'] == 'withdrawal drift' and 'arm_build' in stop['traceback']
            and "require(meta == baseline, 'withdrawal drift')" in stop['traceback'], 'wrong stop')


def only_object(base, restored):
    exact(base.keys(), restored.keys())
    for name in base:
        if name != 'objects':
            exact(base[name], restored[name])
    left, right = base['objects'], restored['objects']
    exact(left.keys(), right.keys())
    exact([k for k in left if left[k] != right[k]], [SETUP])


def builds(root):
    progress = [decode(row) for row in lines(root / 'progress.jsonl')]
    stop = decode((root / 'stop.json').read_bytes())
    terminal(stop, progress)
    bad('false-completion', lambda: terminal(dict(stop, last='complete'), progress))
    bad('premature-withdrawal', lambda: terminal(stop, progress + [{'passed': 'withdraw/build'}]))
    for arm in OBSERVED_ARMS:
        verify_build(root, arm)
    base, variant, restored = [decode((root / f'{arm}.json').read_bytes())
                               for arm in (*OBSERVED_ARMS, 'withdraw')]
    exact(base['plain'], 'c2fbd0b1af71b0f931fad2222354e5e902202a025bd5b5071564430fc071b5db')
    exact(variant['plain'], 'ac3c8f6bf9dd174b5d5f606afb63558e6713febd796798494cffe0b02e9890db')
    exact(variant['dump'], base['dump'])
    only_object(base, restored)
    case = one(ET.parse(root / 'withdraw.xml').iter('testcase'), 'withdrawal CTest')
    require(case.get('status') == 'run' and case.get('name') == 'spk_core_setup'
            and not any(x.tag in ('skipped', 'failure', 'error') for x in case.iter())
            and 'dump_setup: ok' in case.findtext('system-out', ''), 'withdrawal CTest')
    bad('withdrawal-as-identical', lambda: verify_build(root, 'withdraw'))
    bad('missing-drift', lambda: only_object(base, base))
    bad('other-host', lambda: only_object(base, dict(restored, host=variant['host'])))
    extra = dict(restored['objects'])
    extra[next(k for k in extra if k != SETUP)] = 'changed'
    bad('other-object', lambda: only_object(base, dict(restored, objects=extra)))
    print('Last checked', stop['last'], 'then spk_core_setup ran. Withdrawal blocked by object mismatch.')
    print('Only setup_cache.cpp.o differs on withdrawal. Base, effective, withdrawal object SHA256')
    print(*(r['objects'][SETUP] for r in (base, variant, restored)), sep='\n')


def events(root, folder, seq, arm):
    host = Trace(one(folder.glob('*.trace'), 'host'))
    exact(decode((folder / 'exit.json').read_bytes())['sampled'], [host.pid])
    if folder == root / 'entry':
        exact(host.get('export_frame'), [])
        return 0
    exports = host.get('export_frame')
    exact(len(exports), len(seq))
    require(all(q['r']['print_cached'] is True for q in exports), 'delivery cache classification')
    built = [r[1] for r in host.history if r[2] == 'build']
    expected = [LIGHT[x] for x in dict.fromkeys(seq if arm == 'effective' else seq[0])]
    exact(built, expected)
    return len(exports)


def outputs(study):
    study.results(OBSERVED_ARMS)
    exact(len(study.samples), 48)
    exact(len(study.pids), 13)
    for channel in OUTPUTS:
        for seq in SEQUENCES:
            for i, label in enumerate(seq):
                _, old_lut, old = study.samples['base', seq, channel, i]
                _, new_lut, new = study.samples['effective', seq, channel, i]
                _, cold_lut, cold = study.samples['base', label, channel, 0]
                exact(new, cold)
                exact(new_lut[4], cold_lut[4])
                if label == seq[0]:
                    exact(old, new)
                else:
                    require(old_lut[4] != cold_lut[4] and old != cold, 'missing baseline effect')
                    bad(f'{channel}-{seq}-stale-pixels', lambda: exact(old, cold))
                    bad(f'{channel}-{seq}-old-table', lambda: exact(old_lut[4], cold_lut[4]))
                    print(channel, seq, 'middle vs cold count/first/max', diff(old, cold), '=>', diff(new, cold))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    root = parser.parse_args().root
    sealed(root)
    builds(root)
    study = Study(root)
    study.entry()
    count = events(root, root / 'entry', None, None)
    for arm in OBSERVED_ARMS:
        for seq in SEQUENCES:
            study.sequence(arm, seq)
            count += events(root, root / arm / seq, seq, arm)
    exact(count, 24)
    outputs(study)
    print('13 interactive hosts, 24 full frames, 24 in-session TIFFs with print_cached=true.')
    print('Rejected controls', len(NEGATIVES), NEGATIVES)
    print('STOPPED. Withdrawal desktop unrun. No completed study or nomination.')


if __name__ == '__main__':
    main()
