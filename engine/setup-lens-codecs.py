#!/usr/bin/env python3
"""Pinned Lensfun calibration database + notice staging (no GLib/Lensfun build).

Downloads and verifies the pinned Lensfun source tarball in
`engine/cmake/lens-codecs-pins.json` and extracts `data/db/*.xml` plus
licence notices directly into the install prefix. Lens matching and
optical math are compiled directly in `engine/host/lens_db.cpp`.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request


def download(pin, target):
    if not target.exists():
        with urllib.request.urlopen(pin['url'], timeout=120) as r:
            target.write_bytes(r.read())
    with target.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != pin['sha256']:
            raise RuntimeError(f'Checksum mismatch: {target}')


def sources(pin, root):
    suffix = '.tar.xz' if pin['url'].endswith('.xz') else '.tar.gz'
    archive = root / (pin['name'] + suffix)
    download(pin, archive)
    dest = root / pin['name']
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            if not (root / member.name).resolve().is_relative_to(dest.resolve()):
                raise RuntimeError(f'Unexpected archive member: {member.name}')
        if not dest.exists():
            tar.extractall(root, filter='data')
        for member in tar.getmembers():
            if member.isfile():
                target = root / member.name
                with target.open('rb') as actual, tar.extractfile(member) as expected:
                    if hashlib.file_digest(actual, 'sha256').digest() != hashlib.file_digest(expected, 'sha256').digest():
                        raise RuntimeError(f'Pinned source was modified: {target}')
    return dest


def main():
    p = argparse.ArgumentParser()
    for flag in ('sources', 'build', 'install'):
        p.add_argument('--' + flag, type=Path, required=True)
    # Retained as optional no-op flags for compatibility with existing build scripts.
    p.add_argument('--cmake', default='cmake')
    p.add_argument('--generator')
    p.add_argument('--cc')
    p.add_argument('--cxx')
    p.add_argument('--make')
    p.add_argument('--toolchain', type=Path)
    p.add_argument('--meson-cross-file', type=Path)
    p.add_argument('--jobs', type=int, default=4)
    a = p.parse_args()

    here = Path(__file__).resolve().parent
    root = a.sources.resolve()
    root.mkdir(parents=True, exist_ok=True)
    prefix = a.install.resolve()

    pins = json.loads((here / 'cmake/lens-codecs-pins.json').read_text(encoding='utf-8-sig'))
    lens = sources(pins['sources'][0], root)

    db_src = lens / 'data/db'
    db_dst = prefix / 'share/lensfun/version_2'
    if db_dst.exists():
        shutil.rmtree(db_dst)
    db_dst.mkdir(parents=True, exist_ok=True)
    xmls = sorted(db_src.glob('*.xml'))
    if not xmls:
        raise RuntimeError(f'No XML lens database files found in {db_src}')
    for xml in xmls:
        shutil.copyfile(xml, db_dst / xml.name)

    notices = prefix / 'share/spektralab-lens'
    notices.mkdir(parents=True, exist_ok=True)
    for name, file in [
        ('Lensfun-GPL.txt', lens / 'COPYING'),
        ('Lensfun-LGPL.txt', lens / 'COPYING.LESSER'),
        ('Lensfun-database-CC-BY-SA-3.0.txt', lens / 'data/COPYING.CC_BY-SA_3.0'),
        ('Lensfun-README.txt', lens / 'README.md'),
    ]:
        shutil.copyfile(file, notices / name)
    shutil.copyfile(here / 'cmake/lens-codecs-pins.json', notices / 'lens-codecs-pins.json')
    (notices / 'README.txt').write_text(
        'Lensfun calibration database: CC-BY-SA-3.0.\n'
        'Ported lens correction algorithms: derived from Lensfun (LGPL-3.0-or-later) under GPL-3.0-or-later.\n'
        'Database source pin and checksum: lens-codecs-pins.json; staged by engine/setup-lens-codecs.py.\n',
        encoding='utf-8',
    )
    print(f'Staged {len(xmls)} Lensfun XML database files and notices:', prefix)


if __name__ == '__main__':
    main()
