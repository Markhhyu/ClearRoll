"""Read one sealed R3 archive offline. A stopped job is never a completed experiment."""
import argparse
import hashlib
from pathlib import Path
import re

from independent import exact, require, sha

BATCHES = {
    '52481339145': dict(head='46d9d3d33f4d6bd33e4780e2497d6e17921cfc93',
                        product='073a7ad7195c9939ae7f5f52f26ca4d997377149',
                        manifest='37880b9bbc64509eb5f087810051c4cc09ce742e9b4f43aef2c289ad7503706c',
                        missing=['entry/Packs/.lock']),
}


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



if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('run', choices=BATCHES)
    parser.add_argument('folder', type=Path)
    opts = parser.parse_args()
    verify_folder(opts.folder, opts.run)
