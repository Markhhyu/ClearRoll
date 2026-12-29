"""Single guarded hosted acquisition. The only desktop application started is the isolated M export."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import time
import traceback

import psutil

from prepare import HERE, M, SETUP, require, sha, workspace, trace_setup, write
import score

root = workspace()
evidence = root / 'original'
m = root / 'm'
stage = m / 'build/host-linux-x64'
binary = m / 'desktop/src-tauri/target/debug/clearroll'
profile = root / 'test'
packs = profile / 'data/Packs'
mib = 1024 ** 2
last = 'build'
started = time.monotonic()
limits = dict(peakHost=0, minFree=2**60, minDisk=2**60, bytes=0)



def check():
    limits['minFree'] = min(limits['minFree'], psutil.virtual_memory().available)
    limits['minDisk'] = min(limits['minDisk'], shutil.disk_usage(root).free)
    limits['bytes'] = sum(p.stat().st_size for p in evidence.rglob('*') if p.is_file())
    require(limits['minFree'] > 1024*mib and limits['minDisk'] > 2048*mib and
            limits['peakHost'] < 4096*mib and limits['bytes'] <= 192*mib, 'resource guard')
    require(time.monotonic() - started < 1800, 'acquisition budget')


def mark(s):
    global last
    check()
    last = s
    print('PASS', s, limits, flush=True)
    with (evidence / 'progress.jsonl').open('a') as f:
        print(json.dumps(dict(passed=s, elapsed=time.monotonic()-started, limits=limits)), file=f)


def unpack(directory):
    raw = directory / 'desktop.log'
    index = None
    rows = []
    with (directory / 'ui.jsonl').open('x') as f:
        for line in raw.read_text(errors='replace').splitlines():
            if line.startswith('R3INDEX '):
                index = json.loads(line[8:])
            if not line.startswith('R3NOTE '):
                continue
            r = json.loads(line[7:])
            if r['event'] in ('installed', 'reject'):
                label = r.get('label', 'reject')
                require(label in ('A', 'B', 'reject') and index, 'missing index')
                with (directory / ('index-' + label + '.json')).open('x') as out:
                    out.write(index)
                index = None
            if 'pixels' in r:
                require(r['file'] in ['0.rgba', '1.rgba', '2.rgba'], 'unexpected frame')
                with (directory / r['file']).open('xb') as out:
                    out.write(base64.b64decode(r.pop('pixels'), validate=True))
            print(json.dumps(r), file=f)
            rows.append(r)
    print([r['event'] for r in rows], flush=True)
    if rows and rows[-1]['event'] == 'failure':
        print(rows[-1]['error'], str(rows[-1]['state'].get('lastError')), flush=True)
    return rows


def launch(seq, arm=None):
    directory = evidence / arm / seq if arm else evidence / seq
    directory.mkdir(parents=True)
    home = root / 'profiles' / (arm or 'init') / seq
    home.mkdir(parents=True)
    (home / 'run').mkdir(mode=0o700)
    cache = profile / 'cache'
    if cache.exists():
        require(cache.resolve() == cache and not any(p.is_symlink() for p in cache.rglob('*')), 'linked cache')
        cache.rename(home / 'prior-cache')
    env = {k: os.environ[k] for k in ('DBUS_SESSION_BUS_ADDRESS', 'DISPLAY', 'XAUTHORITY',
                                      'VK_ICD_FILENAMES', 'VK_DRIVER_FILES') if k in os.environ}
    env.update(PATH='/usr/bin:/bin', LANG='C.UTF-8', HOME=str(home), XDG_CONFIG_HOME=str(home / 'config'),
               XDG_CACHE_HOME=str(home / 'cache'), XDG_DATA_HOME=str(home / 'data'), XDG_RUNTIME_DIR=str(home / 'run'),
               APPDATA=str(home / 'app'), LOCALAPPDATA=str(home / 'local'), WEBVIEW2_USER_DATA_FOLDER=str(home / 'web'),
               TMPDIR=str(home), GDK_BACKEND='x11', LIBGL_ALWAYS_SOFTWARE='1', WEBKIT_DISABLE_DMABUF_RENDERER='1',
               SPEKTRAFILM_VULKAN_STRICT_LIMITS='1', CLEARROLL_HOST_DIR=str(stage),
               CLEARROLL_TEST_BRIDGE='1', CLEARROLL_TEST_DATA_DIR=str(profile), R3_INPUT=str(root / 'input'),
               R3_SEQUENCE=seq, R3_EVIDENCE=str(directory))
    print('START', directory.relative_to(evidence), flush=True)
    check()
    t = time.monotonic()
    hosts = {}
    with (directory / 'desktop.log').open('xb') as log, (directory / 'stderr.log').open('xb') as err:
        proc = sp.Popen([binary], cwd=home, stdout=log, stderr=err, env=env, start_new_session=True)
        try:
            ps = psutil.Process(proc.pid)
            while proc.poll() is None:
                require(time.monotonic() - t < 180, 'desktop timeout')
                try:
                    for p in ps.children(recursive=True):
                        if p.name() == 'clearroll-host':
                            require(Path(p.exe()) == stage / 'clearroll-host', 'unexpected host')
                            hosts[p.pid] = p
                            limits['peakHost'] = max(limits['peakHost'], p.memory_info().rss)
                except psutil.NoSuchProcess:
                    pass
                check()
                time.sleep(.12)
            alive = psutil.wait_procs(list(hosts.values()), timeout=10)[1]
            require(not alive, 'host drain')
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=8)
            write(directory / 'exit.json', dict(code=proc.returncode, pid=proc.pid, sampled=list(hosts),
                  seconds=time.monotonic()-t, limits=limits))
            if not arm and packs.is_dir():
                shutil.copytree(packs, directory / 'Packs')
            rows = unpack(directory)
    require(proc.returncode == 0 and rows and rows[-1]['event'] == 'done', 'desktop stopped before completion')
    require(all(sha((root / 'input' / name).read_bytes()) == digest
                for name, digest in json.loads((evidence / 'seed.json').read_text()).items()), 'input changed')
    if arm:
        require(inventory(packs) == inventory(evidence / 'entry/Packs'), 'installed bytes changed')
    mark((arm or 'admission') + '/' + seq + '/closed')


def inventory(folder, pattern='*'):
    result = {}
    for file in sorted(folder.rglob(pattern)):
        if file.is_file():
            require(not file.is_symlink(), 'unexpected link')
            with file.open('rb') as stream:

                result[str(file.relative_to(folder))] = hashlib.file_digest(stream, 'sha256').hexdigest()
    require(result, 'empty inventory')
    return result


def arm_build(arm):
    # Only after the baseline and the independent gate establish the case.
    source = (root / 'original.cpp').read_bytes()
    if arm != 'base':
        if arm == 'effective':
            from effective import variant
            source = variant(source)
        (m / SETUP).write_text(trace_setup(source.decode()))
        sp.run(['ninja', '-C', 'build/linux', 'clearroll-host', 'spk_dump_setup'], cwd=m, check=True, timeout=300)
        shutil.copyfile(m / 'build/linux/engine/host/clearroll-host', stage / 'clearroll-host')
    sp.run(['ctest', '--test-dir', 'build/linux', '-R', '^spk_core_setup$', '--no-tests=error',
            '--output-on-failure', '--output-junit', str(evidence / (arm + '.xml'))],
           cwd=m, check=True, timeout=120)
    meta = dict(m=M, app=sha(binary.read_bytes()), host=sha((stage / 'clearroll-host').read_bytes()),
                dump=sha((m / 'build/linux/engine/spk_dump_setup').read_bytes()),
                plain=sha(source), observed=sha((m / SETUP).read_bytes()), resources=inventory(stage / 'engine'),
                objects=inventory(m / 'build/linux', '*.o'))
    write(evidence / (arm + '.json'), meta)
    if arm != 'base':
        baseline = json.loads((evidence / 'base.json').read_text())
        require(meta['objects'].keys() == baseline['objects'].keys(), 'object inventory')
        delta = [k for k, v in meta['objects'].items() if v != baseline['objects'][k]]
        require(meta['resources'] == baseline['resources'] and meta['app'] == baseline['app'], 'resource drift')
        if arm == 'effective':
            require(len(delta) == 1 and delta[0].endswith('/setup_cache.cpp.o') and meta['host'] != baseline['host'],
                    'not a single-key contrast')
        else:
            require(meta == baseline, 'withdrawal drift')
    mark(arm + '/build')


def independent(phase):
    args = [sys.executable, '-B', HERE / 'independent.py', evidence] + (['--' + phase] if phase else [])
    with (evidence / ('audit-' + (phase or 'all') + '.txt')).open('xb') as f:
        sp.run(args, stdout=f, check=True, timeout=90)
    mark('independent/' + (phase or 'all'))


def run():
    require(len(list(Path('/usr/share/vulkan/icd.d').glob('lvp_icd*.json'))) == 1, 'single software ICD')
    require(os.environ['VK_DRIVER_FILES'] == os.environ['VK_ICD_FILENAMES'] and
            'lvp_icd' in os.environ['VK_DRIVER_FILES'], 'driver')
    require(not profile.exists(), 'reused profile')
    check()
    arm_build('base')
    launch('entry')
    score.entry(evidence)
    independent('entry')
    for arm in ['base', 'effective', 'withdraw']:
        if arm != 'base':
            arm_build(arm)
        for seq in score.SEQUENCES:
            launch(seq, arm)
            score.analyse(evidence, arm, seq)
            mark(arm + '/' + seq + '/checked')
        if arm == 'base':
            independent('base')
        if arm == 'withdraw':
            independent('')
    write(evidence / 'comparison.json', score.compare(evidence))
    mark('complete')


if __name__ == '__main__':
    try:
        run()
    except BaseException as exc:
        write(evidence / 'stop.json', dict(last=last, error=str(exc), traceback=traceback.format_exc(), limits=limits))
        raise
