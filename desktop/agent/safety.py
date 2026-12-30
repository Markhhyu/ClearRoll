#!/usr/bin/env python3
"""Real CLI/MCP write-safety regression: bindings, fault outcomes, dual previews and diff."""
import argparse, base64, json, os, shutil, struct, subprocess, sys, tempfile, zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke import Lines, png


def png2(path):
    w, h = 32, 32
    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data) & 0xffffffff)
    raw = b''.join(b'\0' + bytes(v for x in range(w) for v in (10 + x, 30 + y, 50)) for y in range(h))
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def jpeg_dims(data):
    b = base64.b64decode(data)
    i = 2
    while i < len(b):
        if b[i] != 0xFF:
            i += 1
            continue
        while i < len(b) and b[i] == 0xFF:
            i += 1
        marker = b[i]
        i += 1
        if marker in (0xD8, 0xD9):
            continue
        ln = int.from_bytes(b[i:i + 2], 'big')
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            return int.from_bytes(b[i + 5:i + 7], 'big'), int.from_bytes(b[i + 3:i + 5], 'big')
        i += ln
    raise AssertionError('JPEG SOF marker missing')


class Run:
    def __init__(self, label, cmd, exe, host, resources, temp_root):
        self.label = label
        self.cmd = cmd
        self.root = Path(tempfile.mkdtemp(prefix=f'clearroll-safety-{label}-'))
        self.profile = self.root / 'profile'
        self.data = self.profile / 'app.clearroll.desktop'
        (self.data / 'Agents').mkdir(parents=True)
        (self.data / 'Agents/access.json').write_text('{"enabled":true}', encoding='utf-8')
        self.tempdir = self.root / 'temp'
        self.tempdir.mkdir()
        self.img = self.root / 'frame.png'
        png(self.img)
        self.env = dict(os.environ, APPDATA=str(self.profile), LOCALAPPDATA=str(self.root / 'local'),
                        XDG_DATA_HOME=str(self.profile), CLEARROLL_TEST_DATA_DIR=str(self.root / 'testdata'),
                        WEBVIEW2_USER_DATA_FOLDER=str(self.root / 'webview'), TEMP=str(self.tempdir), TMP=str(self.tempdir),
                        CLEARROLL_AGENT_APP=str(exe), CLEARROLL_AGENT_HOST=str(host), CLEARROLL_AGENT_RESOURCES=str(resources))
        self.log = (self.root / 'stderr.log').open('w', encoding='utf-8')
        self.host = host
        self.resources = resources

    def close(self):
        try:
            self.log.close()
        finally:
            shutil.rmtree(self.root, ignore_errors=True)

    def cli(self, *args, code=None, env_extra=None):
        env = dict(self.env, **(env_extra or {}))
        p = subprocess.run(self.cmd + list(args), env=env, text=True, encoding='utf-8', capture_output=True, timeout=240)
        if code is not None:
            assert p.returncode == code, (args, p.returncode, p.stdout, p.stderr)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip().startswith('{') else p.stdout)

    def mcp(self, env_extra=None):
        return Lines(self.cmd + ['mcp'], dict(self.env, **(env_extra or {})), self.log)

    @staticmethod
    def tool(server, name, args=None):
        return server.send('tools/call', {'name': name, 'arguments': args or {}}, True)['result']

    @staticmethod
    def good(server, name, args=None):
        r = Run.tool(server, name, args)
        assert not r['isError'], r
        return json.loads(r['content'][0]['text'])

    def sidecar(self):
        files = list((self.data / 'Sidecars').glob('*.spektra.json'))
        assert len(files) == 1, files
        return files[0]

    def write_sidecar(self, mutate):
        path = self.sidecar()
        raw = json.loads(path.read_bytes())
        mutate(raw)
        path.write_text(json.dumps(raw), encoding='utf-8')
        return path


def stop(server):
    try:
        server.stop()
    except Exception:
        pass


def check_compare_delivery(r, patch):
    before = r.sidecar().read_bytes()
    args = {'path': str(r.img), 'patch': patch, 'preview': False}

    def check_paths(body, candidate, baseline, copy=None):
        assert body['previewOrder'] == ['candidate', 'baseline']
        for key, side, target in [('preview', 'candidate', candidate), ('baselinePreview', 'baseline', baseline)]:
            top = copy if side == 'candidate' and copy else target
            if top is None:
                assert key not in body and 'path' not in body['previews'][side]
            else:
                assert Path(body[key]) == top
                assert Path(body['previews'][side]['path']) == (target or top)
                assert jpeg_dims(base64.b64encode(top.read_bytes())) == (
                    body['previews'][side]['width'], body['previews'][side]['height'])
        if copy and candidate:
            assert copy.read_bytes() == candidate.read_bytes()
        assert list(r.tempdir.iterdir()) == []
        assert r.sidecar().read_bytes() == before

    for mask in range(1, 8):
        outdir = r.root / f'cli-{mask}'
        outdir.mkdir()
        candidate = outdir / 'candidate.jpg' if mask & 1 else None
        baseline = outdir / 'baseline.jpg' if mask & 2 else None
        copy = outdir / 'copy.jpg' if mask & 4 else None
        opts = [item for flag, path in [('-o', candidate), ('--baseline-output', baseline), ('--preview', copy)]
                if path for item in (flag, str(path))]
        _, body = r.cli('compare', str(r.img), '--patch', json.dumps(patch), *opts, code=0)
        check_paths(body, candidate, baseline, copy)
        assert set(outdir.iterdir()) == {p for p in (candidate, baseline, copy) if p}

    m = r.mcp()
    try:
        for mask in range(4):
            candidate = r.root / f'mcp-candidate-{mask}.jpg' if mask & 1 else None
            baseline = r.root / f'mcp-baseline-{mask}.jpg' if mask & 2 else None
            opts = {key: str(path) for key, path in [('output', candidate), ('baseline_output', baseline)] if path}
            response = r.tool(m, 'compare_preview', {**args, 'preview': not mask, **opts})
            assert not response['isError']
            text, first, second = response['content']
            check_paths(json.loads(text['text']), candidate, baseline)
            for image, target in [(first, candidate), (second, baseline)]:
                assert image['type'] == 'image' and image['mimeType'] == 'image/jpeg'
                if target:
                    assert base64.b64decode(image['data']) == target.read_bytes()

        # A validation failure before dispatch must invalidate the previous implicit binding.
        assert r.tool(m, 'compare_preview', {**args, 'preview': 'bad'})['isError']
        denied = r.tool(m, 'edit_image', args)
        assert denied['isError'] and denied['structuredContent']['write']['state'] == 'not_written'
        assert r.sidecar().read_bytes() == before
        assert r.good(m, 'compare_preview', args)['token']
        assert r.good(m, 'edit_image', args)['write']['state'] == 'saved'
    finally:
        stop(m)
    _, reopened = r.cli('get', str(r.img), code=0)
    assert reopened['adjustments']['exposure'] == patch['adjustments']['exposure']


def check_runtime(label, cmd, exe, host, resources):
    print(f'[{label}] binding/outcome/preview checks', flush=True)
    r = Run(label, cmd, exe, host, resources, None)
    try:
        # Prompts, schema and direct edits.
        r.cli('edit', str(r.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
        original = r.sidecar().read_bytes()
        m = r.mcp()
        try:
            init = m.send('initialize', {'protocolVersion': '2025-06-18'}, True)['result']
            assert ('process_image' + ' once') not in init['instructions']
            assert 'mutating write' in init['instructions'].lower() and 'never run it automatically' in init['instructions'].lower()
            prompt = m.send('prompts/get', {'name': 'edit_photo', 'arguments': {'path': 'a.png', 'instruction': 'warm'}}, True)['result']
            ptext = prompt['messages'][0]['content']['text']
            assert ('Read describe_image, get_schema and ' + 'process_image') not in ptext and 'Do not run process_image automatically' in ptext
            tools = m.send('tools/list', {}, True)['result']['tools']
            assert len(tools) == 35
            proc = next(t for t in tools if t['name'] == 'process_image')
            assert 'mutating write' in proc['description'].lower() and 'do not run automatically' in proc['description'].lower()
            P = {'adjustments': {'exposure': 0.2}}
            assert r.good(m, 'edit_image', {'path': str(r.img), 'patch': P, 'preview': False})['write']['state'] == 'saved'
            cmp = r.good(m, 'compare_preview', {'path': str(r.img), 'patch': {'adjustments': {'exposure': 0.35}}, 'preview': False})
            assert cmp['token'] and cmp['previewToken'] == cmp['token'] and cmp['binding']
            assert cmp['diff']['comparable'] is True and cmp['diff']['reason'] == 'ok'
            assert r.good(m, 'edit_image', {'path': str(r.img), 'patch': {'adjustments': {'exposure': 0.35}}, 'preview': False})['write']['state'] == 'saved'
        finally:
            stop(m)

        # Stale sidecar, candidate tamper, patch tweak, source mutation and replay.
        m = r.mcp()
        try:
            P = {'adjustments': {'exposure': 0.45}}
            r.good(m, 'compare_preview', {'path': str(r.img), 'patch': P, 'preview': False})
            r.write_sidecar(lambda raw: raw['adjustments'].__setitem__('exposure', 0.12))
            before = r.sidecar().read_bytes()
            assert r.tool(m, 'edit_image', {'path': str(r.img), 'patch': P, 'preview': False})['isError']
            assert r.sidecar().read_bytes() == before
            P1, P2 = {'adjustments': {'exposure': 0.5}}, {'adjustments': {'exposure': 0.51}}
            token = r.good(m, 'compare_preview', {'path': str(r.img), 'patch': P1, 'preview': False})['token']
            before = r.sidecar().read_bytes()
            assert r.tool(m, 'edit_image', {'path': str(r.img), 'patch': P2, 'preview': False, 'token': token})['isError']
            assert r.sidecar().read_bytes() == before
            r.write_sidecar(lambda raw: raw['adjustments'].__setitem__('exposure', 0.13))
            before = r.sidecar().read_bytes()
            assert r.tool(m, 'edit_image', {'path': str(r.img), 'patch': {'adjustments': {'exposure': 0.61}}, 'preview': False})['isError']
            assert r.sidecar().read_bytes() == before
            token = r.good(m, 'compare_preview', {'path': str(r.img), 'patch': P1, 'preview': False})['token']
            other = r.root / 'other.png'
            png(other)
            assert r.tool(m, 'edit_image', {'path': str(other), 'patch': P1, 'preview': False, 'token': token})['isError']
            png2(r.img)
            assert r.tool(m, 'edit_image', {'path': str(r.img), 'patch': P1, 'preview': False, 'token': token})['isError']
        finally:
            stop(m)

        r2 = Run(label + '-replay', cmd, exe, host, resources, None)
        try:
            r2.cli('edit', str(r2.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            original = r2.sidecar().read_bytes()
            m = r2.mcp()
            try:
                P = {'adjustments': {'exposure': 0.4}}
                token = r2.good(m, 'compare_preview', {'path': str(r2.img), 'patch': P, 'preview': False})['token']
                assert r2.good(m, 'edit_image', {'path': str(r2.img), 'patch': P, 'preview': False, 'token': token})['write']['state'] == 'saved'
                r2.sidecar().write_bytes(original)
                assert r2.tool(m, 'edit_image', {'path': str(r2.img), 'patch': P, 'preview': False, 'token': token})['isError']
                assert r2.sidecar().read_bytes() == original
                for bad in ('forged', 'cvr1.bad.bad'):
                    assert r2.tool(m, 'edit_image', {'path': str(r2.img), 'patch': P, 'preview': False, 'token': bad})['isError']
            finally:
                stop(m)
            P = {'adjustments': {'exposure': 0.25}}
            _, cmp = r2.cli('compare', str(r2.img), '--patch', json.dumps(P), code=0)
            assert cmp['token']
            _, out = r2.cli('edit', str(r2.img), '--patch', json.dumps(P), '--token', cmp['token'], code=0)
            assert out['write']['state'] == 'saved'
            _, got = r2.cli('get', str(r2.img), code=0)
            assert got['adjustments']['exposure'] == 0.25
        finally:
            r2.close()

        # Active variant switch invalidates a preview binding.
        rv = Run(label + '-variant', cmd, exe, host, resources, None)
        try:
            rv.cli('edit', str(rv.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            m = rv.mcp()
            try:
                v = rv.good(m, 'photo_versions', {'photo': str(rv.img)})
                rv.good(m, 'save_photo_version', {'photo': str(rv.img), 'revision': v['revision'], 'action': 'copy', 'name': 'v2'})
                v = rv.good(m, 'photo_versions', {'photo': str(rv.img)})
                rv.good(m, 'save_photo_version', {'photo': str(rv.img), 'revision': v['revision'], 'action': 'select', 'id': 'original'})
                P = {'adjustments': {'exposure': 0.3}}
                token = rv.good(m, 'compare_preview', {'path': str(rv.img), 'patch': P, 'preview': False})['token']
                v = rv.good(m, 'photo_versions', {'photo': str(rv.img)})
                rv.good(m, 'save_photo_version', {'photo': str(rv.img), 'revision': v['revision'], 'action': 'select', 'id': v['variants'][1]['id']})
                before = rv.sidecar().read_bytes()
                assert rv.tool(m, 'edit_image', {'path': str(rv.img), 'patch': P, 'preview': False, 'token': token})['isError']
                assert rv.tool(m, 'edit_image', {'path': str(rv.img), 'patch': P, 'preview': False})['isError']
                assert rv.sidecar().read_bytes() == before
            finally:
                stop(m)
        finally:
            rv.close()

        # Pack swap, disable, tamper and rendering preference drift refuse edits.
        for fault in ('swap', 'disable', 'tamper', 'payload', 'rendering'):
            rp = Run(label + '-pack-' + fault, cmd, exe, host, resources, None)
            try:
                packs_root = rp.data / 'Packs'
                pack_id = 'org.example.agent-profile'
                versions = {'1.0.0': 'kodak_portra_400', '2.0.0': 'kodak_ektar_100'}
                for version, bundled in versions.items():
                    inst = packs_root / pack_id / version
                    (inst / 'files' / 'profiles').mkdir(parents=True)
                    files = []
                    for renamed, source in (('pack_film', bundled), ('pack_paper', 'kodak_endura_premier')):
                        prof = json.loads((Path(resources) / 'profiles' / f'{source}.json').read_text(encoding='utf-8'))
                        prof['info']['stock'] = renamed
                        rel = f'files/profiles/{renamed}.json'
                        (inst / rel).write_text(json.dumps(prof), encoding='utf-8')
                        files.append({'path': rel})
                    (inst / 'manifest.json').write_text(json.dumps({
                        'id': pack_id, 'version': version, 'kind': 'profile', 'app': '>=3.5.0', 'files': files,
                    }), encoding='utf-8')
                index = packs_root / 'index.json'
                state = {'schemaVersion': 1, 'packs': {pack_id: {'active': '1.0.0', 'installed': [{'version': '1.0.0'}, {'version': '2.0.0'}]}}}
                index.write_text(json.dumps(state), encoding='utf-8')
                rp.cli('edit', str(rp.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
                m = rp.mcp()
                try:
                    P = {'params': {'filmStock': 'pack_film', 'printStock': 'pack_paper'}}
                    token = rp.good(m, 'compare_preview', {'path': str(rp.img), 'patch': P, 'preview': False})['token']
                    before = rp.sidecar().read_bytes()
                    if fault == 'swap':
                        state['packs'][pack_id]['active'] = '2.0.0'
                        index.write_text(json.dumps(state), encoding='utf-8')
                    elif fault == 'disable':
                        state['packs'][pack_id]['disabled'] = True
                        index.write_text(json.dumps(state), encoding='utf-8')
                    elif fault == 'tamper':
                        manifest = packs_root / pack_id / '1.0.0' / 'manifest.json'
                        data = json.loads(manifest.read_text(encoding='utf-8'))
                        data['name'] = 'Tampered'
                        manifest.write_text(json.dumps(data), encoding='utf-8')
                    elif fault == 'payload':
                        profile = packs_root / pack_id / '1.0.0' / 'files/profiles/pack_film.json'
                        data = json.loads(profile.read_text(encoding='utf-8'))
                        data['info']['name'] = 'Swapped payload'
                        profile.write_text(json.dumps(data), encoding='utf-8')
                    else:
                        (rp.data / 'Agents/rendering.json').write_text(
                            '{"recalculateEffectsAfterCrop":true,"diBlueCompensation":true}', encoding='utf-8')
                    assert rp.tool(m, 'edit_image', {'path': str(rp.img), 'patch': P, 'preview': False, 'token': token})['isError']
                    assert rp.tool(m, 'edit_image', {'path': str(rp.img), 'patch': P, 'preview': False})['isError']
                    assert rp.sidecar().read_bytes() == before
                finally:
                    stop(m)
            finally:
                rp.close()

        # Access revocation refuses without writing.
        r3 = Run(label + '-access', cmd, exe, host, resources, None)
        try:
            r3.cli('edit', str(r3.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            before = r3.sidecar().read_bytes()
            m = r3.mcp()
            try:
                P = {'adjustments': {'exposure': 0.5}}
                r3.good(m, 'compare_preview', {'path': str(r3.img), 'patch': P, 'preview': False})
                (r3.data / 'Agents/access.json').write_text('{"enabled":false}', encoding='utf-8')
                res = r3.tool(m, 'edit_image', {'path': str(r3.img), 'patch': P, 'preview': False})
                assert res['isError']
                assert r3.sidecar().read_bytes() == before
                (r3.data / 'Agents/access.json').write_text('{"enabled":true}', encoding='utf-8')
                res = r3.tool(m, 'edit_image', {'path': str(r3.img), 'patch': P, 'preview': False})
                assert res['isError']
                assert r3.sidecar().read_bytes() == before
            finally:
                stop(m)
        finally:
            r3.close()

        # Journal write fault after commit across all sidecar write tools.
        r4 = Run(label + '-journal', cmd, exe, host, resources, None)
        try:
            r4.cli('edit', str(r4.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            changed = r4.data / 'Agents' / 'changed.json'
            if changed.is_file():
                changed.unlink()
            changed.mkdir()
            m = r4.mcp()
            try:
                for name_tool, args in [
                    ('edit_image', {'path': str(r4.img), 'patch': {'adjustments': {'exposure': 0.2}}, 'preview': False}),
                    ('reset_edit', {'path': str(r4.img), 'preview': False}),
                    ('process_image', {'path': str(r4.img), 'preview': False}),
                    ('place_scene', {'path': str(r4.img), 'highlight': 0, 'shadow': 0, 'preview': False}),
                ]:
                    body = r4.good(m, name_tool, args)
                    assert body['write']['state'] == 'saved' and body['write']['journal']['state'] == 'failed', (name_tool, body)
                v = r4.good(m, 'photo_versions', {'photo': str(r4.img)})
                old_rev, n0 = v['revision'], len(v['variants'])
                body = r4.good(m, 'save_photo_version', {'photo': str(r4.img), 'revision': old_rev, 'action': 'copy', 'name': 'fault'})
                assert body['write']['state'] == 'saved' and body['write']['journal']['state'] == 'failed'
                assert body['revision'] != old_rev and len(body['variants']) == n0 + 1
                assert r4.tool(m, 'save_photo_version', {'photo': str(r4.img), 'revision': old_rev, 'action': 'copy', 'name': 'dup'})['isError']
                assert len(r4.good(m, 'photo_versions', {'photo': str(r4.img)})['variants']) == n0 + 1
            finally:
                stop(m)
        finally:
            r4.close()

        # Preview output failures after commit (CLI occupied target and MCP temp target).
        r5 = Run(label + '-preview', cmd, exe, host, resources, None)
        try:
            occupied = r5.root / 'occupied.jpg'
            occupied.write_bytes(b'keep')
            for op, extra in [('edit', ('--patch', json.dumps({'adjustments': {'exposure': 0.3}}))),
                              ('reset', ()), ('process', ()), ('place', ('--highlight', '0', '--shadow', '0'))]:
                _, out = r5.cli(op, str(r5.img), *extra, '--preview', str(occupied), code=0)
                assert out['write']['state'] == 'saved' and out['write']['preview']['state'] == 'failed', (op, out)
                assert r5.sidecar().exists()
            assert occupied.read_bytes() == b'keep'
            badtemp = r5.root / 'badtemp'
            badtemp.write_text('not a dir', encoding='utf-8')
            m = r5.mcp(env_extra={'TEMP': str(badtemp), 'TMP': str(badtemp)})
            try:
                body = r5.good(m, 'edit_image', {'path': str(r5.img), 'patch': {'adjustments': {'exposure': 0.31}}, 'preview': True})
                assert body['write']['state'] == 'saved' and body['write']['preview']['state'] == 'failed', body
            finally:
                stop(m)
        finally:
            r5.close()

        # Export and registration separation, skipped export and corrupt catalog.
        r6 = Run(label + '-export', cmd, exe, host, resources, None)
        try:
            r6.cli('edit', str(r6.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            _, created = r6.cli('project-save', '--json', json.dumps({'name': 'P', 'brief': 'B', 'shots': [{'title': 'S'}]}), code=0)
            r6.cli('project-link', '--json', json.dumps({'projectId': created['projectId'], 'revision': created['revision'],
                'shotId': created['shots'][0]['id'], 'paths': [str(r6.img)]}), code=0)
            m = r6.mcp()
            try:
                out = r6.good(m, 'export_image', {'path': str(r6.img), 'folder': str(r6.root / 'out1')})
                assert out['export']['state'] == 'written' and out['registration']['state'] == 'recorded', out
                assert Path(out['files'][0]).is_file()
                listing = r6.good(m, 'project_media', {'projectId': created['projectId'], 'kind': 'outputs'})
                matched = [o for o in listing['items'] if o['path'] == out['files'][0]]
                assert matched and 'file' not in matched[0], matched
            finally:
                stop(m)
            db = r6.data / 'Catalog' / 'catalog.sqlite'
            good_db = db.read_bytes()
            db.write_bytes(b'not a sqlite database')
            m = r6.mcp()
            try:
                out = r6.good(m, 'export_image', {'path': str(r6.img), 'folder': str(r6.root / 'out2')})
                assert out['export']['state'] == 'written' and out['registration']['state'] == 'failed', out
                assert 'projectWarning' in out and Path(out['files'][0]).is_file()
                assert r6.tool(m, 'project_media', {'projectId': created['projectId'], 'kind': 'outputs'})['isError']
            finally:
                stop(m)
            db.write_bytes(good_db)
            recipes = r6.data / 'Export' / 'recipes.json'
            recipes.parent.mkdir(parents=True, exist_ok=True)
            recipes.write_text(json.dumps([{'id': 'skip', 'name': 'Skip', 'format': 'jpeg', 'existing': 'skip'}]), encoding='utf-8')
            m = r6.mcp()
            try:
                first = r6.good(m, 'export_image', {'path': str(r6.img), 'recipe': 'Skip', 'folder': str(r6.root / 'skipout')})
                target = Path(first['files'][0])
                before = target.read_bytes()
                second = r6.good(m, 'export_image', {'path': str(r6.img), 'recipe': 'Skip', 'folder': str(r6.root / 'skipout')})
                assert second['export']['state'] == 'skipped' and second['files'] == [] and second['registration']['state'] == 'not_applicable'
                assert target.read_bytes() == before
            finally:
                stop(m)
        finally:
            r6.close()

        # Source overwrite protection through every export target and recipe policy.
        r9 = Run(label + '-source', cmd, exe, host, resources, None)
        try:
            r9.cli('edit', str(r9.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            before = r9.img.read_bytes()
            recipes = r9.data / 'Export' / 'recipes.json'
            recipes.parent.mkdir(parents=True, exist_ok=True)
            recipes.write_text(json.dumps([{
                'id': 'png-overwrite', 'name': 'PNG Overwrite', 'format': 'png', 'bitDepth': 8,
                'existing': 'overwrite',
                'naming': {'order': ['originalName'], 'tokens': ['originalName']},
            }]), encoding='utf-8')
            m = r9.mcp()
            try:
                res = r9.tool(m, 'export_image', {'path': str(r9.img), 'recipe': 'PNG Overwrite', 'folder': str(r9.img.parent)})
                assert res['isError'], res
                detail = json.loads(res['content'][0]['text'])
                assert detail['write']['state'] == 'not_written' and detail['export']['state'] == 'not_written'
                assert detail['registration']['state'] == 'not_applicable'
                assert r9.img.read_bytes() == before
                if os.name == 'nt':
                    alias = str(r9.img.parent).replace('\\', '/')
                    res = r9.tool(m, 'export_image', {'path': str(r9.img), 'recipe': 'PNG Overwrite', 'folder': alias})
                    assert res['isError'], res
                    assert r9.img.read_bytes() == before
                out = r9.root / 'authorized'
                out.mkdir()
                first = r9.good(m, 'export_image', {'path': str(r9.img), 'recipe': 'PNG Overwrite', 'folder': str(out)})
                assert first['export']['state'] == 'written' and Path(first['files'][0]).is_file()
                second = r9.good(m, 'export_image', {'path': str(r9.img), 'recipe': 'PNG Overwrite', 'folder': str(out)})
                assert second['export']['state'] == 'written' and second['files'][0] == first['files'][0]
                assert r9.img.read_bytes() == before
                hole = r9.root / 'pair.png'
                png(hole)
                hole_before = hole.read_bytes()
                pair = r9.root / 'pair.spektrapair'
                pair.write_text(json.dumps({
                    'schemaVersion': 1, 'folder': str(r9.root),
                    'left': {'path': str(hole)}, 'right': {'path': str(hole)},
                }), encoding='utf-8')
                res = r9.tool(m, 'export_image', {'path': str(pair), 'recipe': 'PNG Overwrite', 'folder': str(r9.root)})
                assert res['isError'], res
                assert hole.read_bytes() == hole_before
            finally:
                stop(m)
        finally:
            r9.close()

        # Consumed preview bindings never fall back to direct edits, including key reordering and version switches.
        r10 = Run(label + '-retry', cmd, exe, host, resources, None)
        try:
            m = r10.mcp()
            try:
                P = {'adjustments': {'exposure': 0.30}}
                r10.good(m, 'compare_preview', {'path': str(r10.img), 'patch': P, 'preview': False})
                assert r10.good(m, 'edit_image', {'path': str(r10.img), 'patch': P, 'preview': False})['write']['state'] == 'saved'
                reordered = {'adjustments': {'contrast': 12, 'exposure': 0.31}}
                r10.good(m, 'compare_preview', {'path': str(r10.img), 'patch': reordered, 'preview': False})
                assert r10.good(m, 'edit_image', {'path': str(r10.img), 'patch': reordered, 'preview': False})['write']['state'] == 'saved'
                before = r10.sidecar().read_bytes()
                swapped = {'adjustments': {'exposure': 0.31, 'contrast': 12}}
                assert r10.tool(m, 'edit_image', {'path': str(r10.img), 'patch': swapped, 'preview': False})['isError']
                assert r10.sidecar().read_bytes() == before
                previous = r10.good(m, 'photo_versions', {'photo': str(r10.img)})
                r10.good(m, 'save_photo_version', {'photo': str(r10.img), 'revision': previous['revision'], 'action': 'copy', 'name': 'second'})
                r10.cli('edit', str(r10.img), '--patch', json.dumps({'adjustments': {'saturation': -30, 'exposure': 0.85}}), code=0)
                before = r10.sidecar().read_bytes()
                assert r10.tool(m, 'edit_image', {'path': str(r10.img), 'patch': P, 'preview': False})['isError']
                assert r10.sidecar().read_bytes() == before
                assert r10.good(m, 'get_edit', {'path': str(r10.img)})['adjustments']['exposure'] == 0.85
            finally:
                stop(m)
        finally:
            r10.close()

        # Explicit preview destinations never overwrite a source, alias or pair hole.
        r11 = Run(label + '-preview-source', cmd, exe, host, resources, None)
        try:
            left = r11.img
            right = r11.root / 'right.png'
            png(right)
            alias = r11.root / 'alias.png'
            os.link(left, alias)
            pair = r11.root / 'pair.spektrapair'
            pair.write_text(json.dumps({
                'schemaVersion': 1, 'folder': str(r11.root),
                'left': {'path': str(left)}, 'right': {'path': str(right)},
            }), encoding='utf-8')
            original = {p: p.read_bytes() for p in (left, right, alias)}
            m = r11.mcp()
            try:
                for target in (left, right, alias):
                    res = r11.tool(m, 'preview_image', {'path': str(left), 'output': str(target), 'long_edge': 64})
                    assert res['isError'], (target, res)
                    assert target.read_bytes() == original[target]
                res = r11.tool(m, 'preview_image', {'path': str(pair), 'output': str(left), 'long_edge': 64})
                assert res['isError'], res
                assert left.read_bytes() == original[left]
                res = r11.tool(m, 'compare_preview', {
                    'path': str(left), 'patch': {'adjustments': {'exposure': 0.2}},
                    'preview': True, 'output': str(alias), 'baseline_output': str(right), 'long_edge': 64,
                })
                assert res['isError'], res
                assert left.read_bytes() == original[left] and right.read_bytes() == original[right] and alias.read_bytes() == original[alias]
            finally:
                stop(m)
            for target in (left, alias):
                code, out = r11.cli('preview', str(left), '-o', str(target), '--long-edge', '64')
                assert code in (1, 2), (target, code, out)
                assert target.read_bytes() == original[target]
            assert left.read_bytes() == original[left] and alias.read_bytes() == original[alias]
        finally:
            r11.close()

        # Pre-write refusals report not_written and leave sidecars untouched.
        r7 = Run(label + '-refuse', cmd, exe, host, resources, None)
        try:
            r7.cli('edit', str(r7.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            before = r7.sidecar().read_bytes()
            m = r7.mcp()
            try:
                for bad in ({'params': {'filmFormatMM': 24}}, {'params': {'exposureCompensationEV': 9}}):
                    res = r7.tool(m, 'edit_image', {'path': str(r7.img), 'patch': bad, 'preview': False})
                    assert res['isError'] and json.loads(res['content'][0]['text'])['write']['state'] == 'not_written', res
                    assert r7.sidecar().read_bytes() == before
            finally:
                stop(m)
            future = json.loads(before)
            future['schemaVersion'] = 999
            r7.sidecar().write_text(json.dumps(future), encoding='utf-8')
            fb = r7.sidecar().read_bytes()
            m = r7.mcp()
            try:
                res = r7.tool(m, 'edit_image', {'path': str(r7.img), 'patch': {'adjustments': {'exposure': 0.2}}, 'preview': False})
                assert res['isError'] and json.loads(res['content'][0]['text'])['write']['state'] == 'not_written'
                assert r7.sidecar().read_bytes() == fb
            finally:
                stop(m)
        finally:
            r7.close()

        # Dual previews, single long_edge, comparable diff and temp cleanup.
        r8 = Run(label + '-diff', cmd, exe, host, resources, None)
        try:
            r8.cli('edit', str(r8.img), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}), code=0)
            before = r8.sidecar().read_bytes()
            m = r8.mcp()
            try:
                P = {'adjustments': {'exposure': 0.4}}
                res = m.send('tools/call', {'name': 'compare_preview', 'arguments': {'path': str(r8.img), 'patch': P, 'preview': False}}, True)['result']
                assert not res['isError'] and len(res['content']) == 1
                assert list(r8.tempdir.iterdir()) == []
                res = m.send('tools/call', {'name': 'compare_preview', 'arguments': {'path': str(r8.img), 'patch': P, 'preview': True}}, True)['result']
                imgs = [c for c in res['content'] if c['type'] == 'image']
                assert len(imgs) == 2, len(imgs)
                body = json.loads(res['content'][0]['text'])
                assert body['long_edge'] == 512 and body['previewOrder'] == ['candidate', 'baseline']
                cw, ch = jpeg_dims(imgs[0]['data'])
                bw, bh = jpeg_dims(imgs[1]['data'])
                assert (cw, ch) == (body['candidate']['analytics']['width'], body['candidate']['analytics']['height'])
                assert (bw, bh) == (body['baseline']['analytics']['width'], body['baseline']['analytics']['height'])
                assert body['previews']['candidate']['width'] == cw and body['previews']['baseline']['width'] == bw
                assert r8.sidecar().read_bytes() == before
                assert list(r8.tempdir.iterdir()) == []
                res = m.send('tools/call', {'name': 'compare_preview', 'arguments': {'path': str(r8.img), 'patch': {'geometry': {'quarterTurns': 1}}, 'preview': False}}, True)['result']
                d = json.loads(res['content'][0]['text'])['diff']
                assert d['comparable'] is False and d['reason'] == 'dimensions_differ' and d['sampleCount'] == 0
                for key in ('meanAbsDiffRgb', 'maxAbsDiffRgb', 'meanLumaDelta', 'changedPixelFraction'):
                    assert d[key] is None
            finally:
                stop(m)
            check_compare_delivery(r8, P)
        finally:
            r8.close()
    finally:
        r.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('exe', 'reference', 'host', 'resources', 'node'):
        parser.add_argument(f'--{option}', type=lambda p: Path(p).resolve(), required=True)
    a = parser.parse_args()
    check_runtime('rust', [str(a.exe), '--agent-native'], a.exe, a.host, a.resources)
    check_runtime('node', [str(a.node), str(a.reference)], a.exe, a.host, a.resources)
    cross_runtime(a.exe, a.reference, a.host, a.resources, a.node)
    print('CLI/MCP write-safety regression PASS')


def cross_runtime(exe, reference, host, resources, node):
    root = Path(tempfile.mkdtemp(prefix='clearroll-safety-cross-'))
    profile = root / 'profile'
    data = profile / 'app.clearroll.desktop'
    (data / 'Agents').mkdir(parents=True)
    (data / 'Agents/access.json').write_text('{"enabled":true}', encoding='utf-8')
    tempdir = root / 'temp'
    tempdir.mkdir()
    env = dict(os.environ, APPDATA=str(profile), LOCALAPPDATA=str(root / 'local'),
               XDG_DATA_HOME=str(profile), CLEARROLL_TEST_DATA_DIR=str(root / 'testdata'),
               WEBVIEW2_USER_DATA_FOLDER=str(root / 'webview'), TEMP=str(tempdir), TMP=str(tempdir),
               CLEARROLL_AGENT_APP=str(exe), CLEARROLL_AGENT_HOST=str(host),
               CLEARROLL_AGENT_RESOURCES=str(resources))
    rust = [str(exe), '--agent-native']
    node_cmd = [str(node), str(reference)]
    log = (root / 'stderr.log').open('w', encoding='utf-8')

    def cli(cmd, *args, code=0):
        p = subprocess.run(cmd + list(args), env=env, text=True, encoding='utf-8', capture_output=True, timeout=240)
        assert p.returncode == code, (args, p.returncode, p.stdout, p.stderr)
        return json.loads(p.stdout)

    try:
        img = root / 'frame.png'
        png(img)
        patch = {'adjustments': {'exposure': 0.15}}
        rust_cmp = cli(rust, 'compare', str(img), '--patch', json.dumps(patch))
        node_cmp = cli(node_cmd, 'compare', str(img), '--patch', json.dumps(patch))
        assert rust_cmp['previewToken'] == node_cmp['previewToken'], (rust_cmp['binding'], node_cmp['binding'])
        result = cli(node_cmd, 'edit', str(img), '--patch', json.dumps(patch), '--token', rust_cmp['previewToken'])
        assert result['write']['state'] == 'saved'
        assert cli(rust, 'get', str(img))['adjustments']['exposure'] == 0.15

        img2 = root / 'frame2.png'
        png(img2)
        patch2 = {'adjustments': {'exposure': 0.25}}
        node_cmp2 = cli(node_cmd, 'compare', str(img2), '--patch', json.dumps(patch2))
        result2 = cli(rust, 'edit', str(img2), '--patch', json.dumps(patch2), '--token', node_cmp2['previewToken'])
        assert result2['write']['state'] == 'saved'
        assert cli(node_cmd, 'get', str(img2))['adjustments']['exposure'] == 0.25

        img3 = root / 'frame3.png'
        png(img3)
        cli(rust, 'edit', str(img3), '--patch', json.dumps({'adjustments': {'exposure': 0.1}}))
        token = cli(node_cmd, 'compare', str(img3), '--patch', json.dumps({'adjustments': {'exposure': 0.3}}))['previewToken']
        side = next((data / 'Sidecars').glob('frame3.png-*.spektra.json'))
        raw = json.loads(side.read_bytes())
        raw['adjustments']['exposure'] = 0.11
        side.write_text(json.dumps(raw), encoding='utf-8')
        before = side.read_bytes()
        denied = cli(rust, 'edit', str(img3), '--patch', json.dumps({'adjustments': {'exposure': 0.3}}),
                     '--token', token, code=2)
        assert denied['write']['state'] == 'not_written'
        assert side.read_bytes() == before
    finally:
        log.close()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    main()
