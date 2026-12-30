#!/usr/bin/env python3
"""Real bundled CLI + MCP + native host; all source/store/output files are owned fixtures."""
import argparse, hashlib, json, os, queue, shutil, struct, subprocess, tempfile, threading, zlib
from pathlib import Path

def png(path):
    def chunk(name,data): return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data)&0xffffffff)
    w,h=64,48
    raw=b''.join(b'\0'+bytes(v for x in range(w) for v in (20+x*3,20+y*4,20+(x+y)%60*3)) for y in range(h))
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b''))

class Lines:
    def __init__(self,args,env,log):
        self.p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,encoding='utf-8',env=env)
        self.lines=queue.Queue(); self.serial=0
        def reader():
            for line in self.p.stdout: self.lines.put(line)
        threading.Thread(target=reader,daemon=True).start()
    def send(self,method,params=None,rpc=False):
        self.serial+=1; request={'id':self.serial,'method':method,'params':params or {}}
        if rpc: request['jsonrpc']='2.0'
        self.p.stdin.write(json.dumps(request)+'\n');self.p.stdin.flush()
        reply=json.loads(self.lines.get(timeout=120)); assert reply['id']==self.serial,reply;return reply
    def stop(self):
        self.p.stdin.close();self.p.wait(timeout=30);assert self.p.returncode==0

def check_local_grade(image, cli, good):
    args = {'path': str(image), 'long_edge': 64}
    before = good('analyze_image', args)['analytics']['checksum']
    layer = dict(id='detail', kind='radial', cx=.5, cy=.5, x0=.5, y0=0, x1=.5, y1=1,
                 radius=1, feather=.1, invert=False, exposure=0, contrast=0, saturation=0,
                 temperature=0, tint=0, highlights=0, shadows=0, clarity=100)
    patch = {'adjustments': {'local': [layer]}}
    comparison = good('compare_preview', {**args, 'patch': patch, 'preview': False})
    changed = comparison['candidate']['analytics']['checksum']
    assert changed != before and comparison['baseline']['analytics']['checksum'] == before
    cli('edit', str(image), '--patch', json.dumps(patch))
    assert good('get_edit', {'path': str(image)})['adjustments']['local'][0]['clarity'] == 100
    assert cli('analyze', str(image), '--long-edge', '64')['analytics']['checksum'] == changed

def check_composite_masks(image, cli, good):
    args = {'path': str(image), 'long_edge': 64}
    shape = dict(kind='radial', cx=.5, cy=.5, x0=.5, y0=0, x1=.5, y1=1,
                 radius=1, feather=.1, invert=False)
    cutout = {**shape, 'op': 'subtract', 'radius': .25}
    local = dict(exposure=1, contrast=0, saturation=0, temperature=0, tint=0,
                 highlights=0, shadows=0, opacity=.8, lumaLow=-.5, lumaHigh=1.5)
    for key, grade in [('local', local), ('dodgeBurn', {'ev': 1})]:
        layer = {**shape, **grade, 'id': 'composite'}
        full = {'local': [], 'dodgeBurn': [], key: [layer]}
        cli('edit', str(image), '--patch', json.dumps({'adjustments': full}))
        base = good('analyze_image', args)['analytics']['checksum']
        layer['components'] = [cutout]
        good('compare_preview', {'path': str(image), 'patch': {'adjustments': full}, 'preview': False})
        good('edit_image', {'path': str(image), 'patch': {'adjustments': full}, 'preview': False})
        reopened = cli('get', str(image))['adjustments'][key][0]
        assert reopened['components'][0]['op'] == 'subtract'
        assert good('analyze_image', args)['analytics']['checksum'] != base, key

def check_pinned_profiles(data, resources, sidecar, root, image, cli, tool, good):
    pack_id, stock = 'org.example.agent-profile', 'agent_pinned_fixture'
    paper = 'agent_paper_fixture'
    packs_root = data/'Packs'
    versions = {'1.0.0': 'kodak_portra_400', '2.0.0': 'kodak_ektar_100'}
    for version, bundled in versions.items():
        installed = packs_root/pack_id/version
        (installed/'files'/'profiles').mkdir(parents=True)
        # Reuse existing measured profiles. Only the stock identity is changed.
        files = []
        for renamed, source in ((stock, bundled), (paper, 'kodak_endura_premier')):
            profile = json.loads((resources/'profiles'/f'{source}.json').read_text(encoding='utf-8'))
            profile['info']['stock'] = renamed
            rel = f'files/profiles/{renamed}.json'
            (installed/rel).write_text(json.dumps(profile), encoding='utf-8')
            files.append({'path': rel})
        (installed/'manifest.json').write_text(json.dumps({
            'id': pack_id, 'version': version, 'kind': 'profile', 'app': '>=3.5.0', 'files': files,
        }), encoding='utf-8')
    index = packs_root/'index.json'
    pack_state = {'schemaVersion': 1, 'packs': {
        pack_id: {'active': '2.0.0', 'installed': [{'version': version} for version in versions]},
    }}
    index.write_text(json.dumps(pack_state), encoding='utf-8')

    original = sidecar.read_bytes()
    pinned = json.loads(original)
    pinned['params']['filmStock'] = stock
    pinned['params']['printStock'] = paper
    pinned['packs'] = {kind: {'id': pack_id, 'version': '1.0.0'} for kind in ('film', 'print')}
    args = {'path': str(image), 'long_edge': 64}
    try:
        sidecar.write_text(json.dumps(pinned), encoding='utf-8')
        old_preview, cli_preview = root/'old-pack.jpg', root/'old-pack-cli.jpg'
        good('preview_image', {**args, 'output': str(old_preview)})
        cli('preview', str(image), '-o', str(cli_preview), '--long-edge', '64')
        assert all(path.read_bytes().startswith(b'\xff\xd8') for path in (old_preview, cli_preview))
        old_pixels = good('analyze_image', args)['analytics']['checksum']
        assert cli('analyze', str(image), '--long-edge', '64')['analytics']['checksum'] == old_pixels
        old_export = good('export_image', {'path': str(image), 'folder': str(root/'old-pack-export')})
        assert len(old_export['files']) == 1 and Path(old_export['files'][0]).is_file()

        for ref in pinned['packs'].values():
            ref['version'] = '2.0.0'
        sidecar.write_text(json.dumps(pinned), encoding='utf-8')
        active_preview = root/'active-pack.jpg'
        good('preview_image', {**args, 'output': str(active_preview)})
        active_pixels = good('analyze_image', args)['analytics']['checksum']
        assert active_pixels != old_pixels, 'retained pin rendered as the active profile'

        sidecar.write_bytes(original)
        active = {'id': pack_id, 'version': '2.0.0'}
        listed = good('list_stocks')
        assert next(film['pack'] for film in listed['films'] if film['id'] == stock) == active
        assert next(print_stock['pack'] for print_stock in cli('stocks')['papers'] if print_stock['id'] == paper) == active
        fields = {field['path']: field for field in good('get_schema')['fields']}
        assert stock in fields['params.filmStock']['enum'] and paper in fields['params.printStock']['enum']
        patch = {'params': {'filmStock': stock, 'printStock': paper}}
        cli('edit', str(image), '--patch', json.dumps(patch))
        assert json.loads(sidecar.read_bytes())['packs'] == {'film': active, 'print': active}
        assert good('analyze_image', args)['analytics']['checksum'] == active_pixels

        pack_state['packs'][pack_id]['disabled'] = True
        index.write_text(json.dumps(pack_state), encoding='utf-8')
        assert all(film['id'] != stock for film in good('list_stocks')['films'])
        disabled_bytes = sidecar.read_bytes()
        assert tool('edit_image', {'path': str(image), 'patch': patch, 'preview': False})['isError']
        assert sidecar.read_bytes() == disabled_bytes
        pack_state['packs'][pack_id]['disabled'] = False
        index.write_text(json.dumps(pack_state), encoding='utf-8')

        for ref in pinned['packs'].values():
            ref['version'] = '9.0.0'
        sidecar.write_text(json.dumps(pinned), encoding='utf-8')
        missing, saved = root/'missing-pack.jpg', sidecar.read_bytes()
        failure = tool('preview_image', {**args, 'output': str(missing)})
        assert failure['isError'] and 'Pinned content pack unavailable' in failure['content'][0]['text'], failure
        assert not missing.exists() and sidecar.read_bytes() == saved
        print(f'L1 film/paper selection and exact pins: retained CLI/MCP {old_pixels}, active MCP {active_pixels}')
    finally:
        sidecar.write_bytes(original)

def check_projects(root, cli, good, tool):
    import base64
    source = root/'创作项目.png'
    png(source)
    path = str(source)
    digest = hashlib.sha256(source.read_bytes()).digest()
    plan = {'name': 'After class', 'brief': 'Window light', 'shots': [{'title': 'Last row'}, {'title': 'Steps'}]}
    created = cli('project-save', '--json', json.dumps(plan))
    project = {'projectId': created['projectId']}
    assert cli('projects')['items'][0]['projectId'] == project['projectId']
    def token(result):
        return {**project, 'revision': result['revision']}
    link = {**token(created), 'shotId': created['shots'][0]['id'], 'paths': [source.as_posix()]}
    assert tool('link_project', {**link, 'paths': [path, str(root/'absent.ARW')]})['isError']
    assert good('get_project', project)['sources'] == 0
    linked = good('link_project', link)
    assert linked['sources'] == 1 and tool('link_project', link)['isError']
    assert tool('save_project', {**plan, **token(linked)})['isError']
    rated = good('review_project', {**token(linked), 'items': [{'path': path, 'rating': 4, 'flag': 'pick'}]})
    row = cli('project-media', '--json', json.dumps({**project, 'kind': 'sources'}))['items'][0]
    assert row['path'] == path and row['rating'] == 4 and row['flag'] == 'pick'
    preview = {**token(rated), 'kind': 'sources', 'paths': [path], 'edge': 128}
    sheet = cli('project-preview', '--json', json.dumps(preview))
    assert base64.b64decode(sheet['contactSheet']).startswith(b'\x89PNG')
    assert tool('preview_project', {**preview, 'kind': 'outputs'})['isError']
    versions = cli('versions', '--json', json.dumps({'photo': path}))
    def version(action, previous, **opts):
        return good('save_photo_version', {'photo': path, 'revision': previous['revision'], 'action': action, **opts})
    copy = version('copy', versions, name='B')
    assert tool('save_photo_version', {'photo': path, 'action': 'copy', 'name': 'stale', 'revision': versions['revision']})['isError']
    saved = version('snapshot', copy, name='before')
    assert copy['activeVariantId'] != 'original' and len(saved['variants']) == 2
    good('compare_preview', {'path': path, 'patch': {'adjustments': {'exposure': .3}}, 'preview': False})
    good('edit_image', {'path': path, 'patch': {'adjustments': {'exposure': .3}}, 'preview': False})
    assert good('get_edit', {'path': path})['adjustments']['exposure'] == .3
    exported = good('export_image', {'path': path, 'folder': str(root/'project export')})
    assert 'projectWarning' not in exported, exported
    assert exported['registration']['state'] == 'recorded'
    assert exported['readBack']['export'] == exported['export']['readBack']
    assert exported['readBack']['export']['contentStatus'] == 'matched'
    assert exported['readBack']['registration']['contentStatus'] == 'matched'
    assert 'contentSha256' not in exported['outcome']
    listing = good('project_media', {**project, 'kind': 'outputs'})
    output = listing['items'][0]
    assert output['path'] == exported['files'][0] and output['grade']['id'] == copy['activeVariantId'], output
    selected = version('select', good('photo_versions', {'photo': path}), id='original')
    assert good('get_edit', {'path': path})['adjustments']['exposure'] == 0
    version('restore', selected, id=saved['snapshots'][0]['id'])
    assert good('get_edit', {'path': path})['adjustments']['exposure'] == 0
    second = cli('export', path, '--to', str(root/'project second'))['files'][0]
    listing = good('project_media', {**project, 'kind': 'outputs'})
    assert listing['items'][0]['path'] == second and listing['total'] == 2
    refs = [{'path': o['path'], 'exportedAt': o['exportedAt']} for o in reversed(listing['items'])]
    sheet = tool('preview_project', {**token(listing), 'kind': 'outputs', 'paths': [f['path'] for f in refs], 'edge': 128})
    assert not sheet['isError'] and sheet['content'][1]['mimeType'] == 'image/png', sheet
    assert struct.unpack('>II', base64.b64decode(sheet['content'][1]['data'])[16:24]) == (256, 128)
    draft = {'title': 'Window', 'body': 'hello', 'media': refs, 'music': 'BGM 106 bpm'}
    current = token(listing)
    for channel in ['rednote', 'douyin', 'instagram', 'zhihu', 'wechat']:
        args = {**current, 'channel': channel, 'draft': draft}
        current = token(good('save_post_draft', args))
        assert tool('save_post_draft', args)['isError']
    for invalid in [{'publish': True}, {'media': [refs[0], refs[0]]}, {'media': [dict(refs[0], exportedAt=0)]}]:
        assert tool('save_post_draft', {**args, **current, 'draft': invalid})['isError']
    result = cli('project', '--json', json.dumps(project))
    def statuses():
        return {f['path']: set(f['publishedOn']) for f in good('project_media', {**project, 'kind': 'outputs'})['items']}
    assert not any(statuses().values())
    mark = {**current, 'channel': 'rednote', 'status': 'published', 'media': refs}
    for bad in [[], [refs[0], refs[0]], [refs[0], dict(refs[1], exportedAt=0)]]:
        assert tool('set_publication_status', {**mark, 'media': bad})['isError']
    current = token(good('set_publication_status', mark))
    assert tool('set_publication_status', mark)['isError']
    current = token(cli('post-status', '--json', json.dumps({**mark, **current, 'channel': 'douyin', 'media': refs[:1]})))
    assert statuses() == {refs[0]['path']: {'douyin', 'rednote'}, second: {'rednote'}}
    good('set_publication_status', {**mark, **current, 'status': 'unpublished'})
    assert statuses() == {refs[0]['path']: {'douyin'}, second: set()}
    assert cli('project', '--json', json.dumps(project))['drafts'] == result['drafts']
    assert len(result['drafts']) == 5 and result['drafts']['douyin']['media'] == refs
    assert result['drafts']['douyin']['music'] == 'BGM 106 bpm'
    # A project revision is unchanged by an external file replacement. Both
    # a fresh CLI process and the open MCP session must still reject the file.
    registered = refs[0]['path']  # Preserve the original separator spelling for exact API references.
    artifact = Path(registered)
    assert artifact.resolve().parent == (root/'project export').resolve()
    assert not artifact.is_symlink() and artifact.stat().st_nlink == 1
    original = artifact.read_bytes()
    assert len(original) > 16
    before = good('get_project', project)
    assert 'contentSha256' not in json.dumps(before)
    unchanged = token(before)
    stamp = artifact.stat()
    swapped = original[:-1] + bytes([original[-1] ^ 1])
    try:
        artifact.write_bytes(swapped)
        os.utime(artifact, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        assert artifact.stat().st_mtime_ns == stamp.st_mtime_ns and artifact.stat().st_size == stamp.st_size
        for state in ['changed', 'unknown']:
            row = next(o for o in good('project_media', {**project, 'kind': 'outputs'})['items']
                       if o['path'] == registered)
            assert row['contentStatus'] == state and row['publishedOn'] == []
            assert row['historicalPublishedOn'] == ['douyin'] and 'contentSha256' not in row
            for _ in range(2):
                summary = cli('project', '--json', json.dumps(project))
                assert summary['revision'] == unchanged['revision']
                assert summary['drafts']['rednote']['media'] == refs[1:]
                assert summary['drafts']['rednote']['historicalMedia'] == [dict(refs[0], contentStatus=state)]
            assert tool('set_publication_status', {**mark, **unchanged})['isError']
            assert tool('save_post_draft', {**unchanged, 'draft': draft, 'channel': 'wechat'})['isError']
            assert tool('preview_project', {**unchanged, 'kind': 'outputs', 'paths': [registered]})['isError']
            if state == 'changed':
                assert artifact.read_bytes() == swapped
                artifact.unlink()
            else:
                assert not artifact.exists()
    finally:
        artifact.write_bytes(original)
    assert good('get_project', project) == before
    assert statuses() == {refs[0]['path']: {'douyin'}, second: set()}
    print('Output identity: same length and time, missing, CLI restart, MCP preview, draft, marks, restore PASS')
    assert hashlib.sha256(source.read_bytes()).digest() == digest
    print('Creative project: CLI/MCP, versions, two real exports, previews and five local channels PASS')

def run(app,host,resources,agents=None,exe=None,extra_inputs=(),native=False,launcher=None):
    with tempfile.TemporaryDirectory(prefix='clearroll-agent-smoke-') as temp:
        root=Path(temp);image=root/'源图.png';png(image);digest=hashlib.sha256(image.read_bytes()).hexdigest()
        profile=root/'profile';data=profile/'app.clearroll.desktop';access=data/'Agents/access.json'
        app_exe=exe or (app/'clearroll.exe');agents_dir=agents or (app/'agents')
        node_bin=agents_dir/'node.exe'
        if not node_bin.is_file():
            resolved_node=shutil.which('node')
            if resolved_node:node_bin=Path(resolved_node)
        env=dict(os.environ,APPDATA=str(profile),LOCALAPPDATA=str(root/'local'),XDG_DATA_HOME=str(profile),CLEARROLL_AGENT_APP=str(app_exe))
        if launcher:
            for prefix in ('CLEARROLL', 'SPEKTRALAB'):
                for suffix in ('AGENT_HOST', 'AGENT_RESOURCES', 'HOST_DIR'):
                    env.pop(f'{prefix}_{suffix}', None)
            if os.name == 'nt':
                windows = Path(env.get('SystemRoot', r'C:\Windows'))
                env['PATH'] = os.pathsep.join((str(windows/'System32'), str(windows)))
            cmd=[str(launcher)]
        else:
            env.update(CLEARROLL_AGENT_HOST=str(host),CLEARROLL_AGENT_RESOURCES=str(resources))
            cmd=[str(app_exe),'--agent-native'] if native else [str(node_bin),str(agents_dir/'agent.mjs')]
        def cli(*args,code=0):
            p=subprocess.run(cmd+list(args),env=env,text=True,encoding='utf-8',capture_output=True,timeout=120)
            assert p.returncode==code,(args,p.returncode,p.stdout,p.stderr);return json.loads(p.stdout)
        assert cli('status')['enabled'] is False
        assert cli('schema',code=2)['refused']
        with (root/'stderr.log').open('w',encoding='utf-8') as log:
            m=Lines(cmd+(['--mcp'] if launcher else ['mcp']),env,log)
            try:
                assert m.send('initialize',{'protocolVersion':'2025-06-18'},True)['result']['capabilities']['tools']=={}
                assert len(m.send('tools/list',rpc=True)['result']['tools'])==35
                def tool(name,args=None):return m.send('tools/call',{'name':name,'arguments':args or {}},True)['result']
                def good(name,args=None):
                    r=tool(name,args);assert not r['isError'],r;return json.loads(r['content'][0]['text'])
                assert tool('get_schema')['isError']
                access.parent.mkdir(parents=True,exist_ok=True);access.write_text('{"enabled":true}')
                schema=good('get_schema');assert len(schema['fields'])>100
                stocks=good('list_stocks');assert stocks['films'] and stocks['papers']
                assert good('list_recipes')['recipes']
                # Existing invalid preferences must not silently use different pixels.
                rendering=access.parent/'rendering.json';rendering.write_text('{bad')
                assert tool('get_schema')['isError']
                rendering.write_text('{"recalculateEffectsAfterCrop":true,"diBlueCompensation":true}')
                good('get_schema')
                info=good('describe_image',{'path':str(image)});assert(info['width'],info['height'])==(64,48)
                old=good('get_edit',{'path':str(image)})
                patch={'adjustments':{'exposure':.25},'params':{'grainActive':False,'halationActive':False,'glareActive':False}}
                good('edit_image',{'path':str(image),'patch':patch,'preview':False})
                edited=good('get_edit',{'path':str(image)});assert edited['adjustments']['exposure']==.25
                sidecar=list((data/'Sidecars').glob('*.spektra.json'))[0];saved=sidecar.read_bytes()
                assert tool('edit_image',{'path':str(image),'patch':{'params':{'exposureCompensationEV':9}},'preview':False})['isError']
                assert sidecar.read_bytes()==saved
                future = json.loads(saved)
                future['processVersion'] = 99
                sidecar.write_text(json.dumps(future), encoding='utf-8')
                future_bytes = sidecar.read_bytes()
                refused = root/'unsupported.jpg'
                assert tool('preview_image',{'path':str(image),'output':str(refused)})['isError']
                assert not refused.exists() and sidecar.read_bytes() == future_bytes
                linear = json.loads(saved)
                linear['processVersion'] = 2
                sidecar.write_text(json.dumps(linear), encoding='utf-8')
                linear_bytes = sidecar.read_bytes()
                linear_preview = root/'linear-mcp.jpg'
                good('preview_image', {'path': str(image), 'output': str(linear_preview), 'long_edge': 64})
                assert linear_preview.read_bytes()[:2] == b'\xff\xd8'
                cli_preview = root/'linear-cli.jpg'
                cli('preview', str(image), '-o', str(cli_preview), '--long-edge', '64')
                assert cli_preview.read_bytes()[:2] == b'\xff\xd8'
                linear_export = good('export_image', {'path': str(image), 'folder': str(root/'linear-export')})
                assert len(linear_export['files']) == 1 and Path(linear_export['files'][0]).is_file()
                recipes = data/'Export/recipes.json'
                recipes.parent.mkdir(parents=True, exist_ok=True)
                recipes.write_text(json.dumps([
                    {'id':'smoke-png16','name':'PNG16 smoke','format':'png','bitDepth':16},
                    {'id':'smoke-webp','name':'WebP smoke','format':'webp','bitDepth':8},
                    {'id':'smoke-avif','name':'AVIF smoke','format':'avif','bitDepth':12},
                    {'id':'smoke-jxl','name':'JPEG XL smoke','format':'jxl','bitDepth':16},
                    {'id':'smoke-exr','name':'EXR smoke','format':'exr','bitDepth':32},
                ]), encoding='utf-8')
                try:
                    png16_mcp = good('export_image', {'path': str(image), 'recipe': 'PNG16 smoke', 'folder': str(root/'png16-mcp')})
                    png16_cli = cli('export', str(image), '--recipe', 'PNG16 smoke', '--to', str(root/'png16-cli'))
                    for result in (png16_mcp, png16_cli):
                        assert len(result['files']) == 1
                        output = Path(result['files'][0]).read_bytes()
                        assert output.startswith(b'\x89PNG\r\n\x1a\n') and output[24:26] == bytes([16, 2])
                    webp_mcp = good('export_image', {'path': str(image), 'recipe': 'WebP smoke', 'folder': str(root/'webp-mcp')})
                    webp_cli = cli('export', str(image), '--recipe', 'WebP smoke', '--to', str(root/'webp-cli'))
                    for result in (webp_mcp, webp_cli):
                        assert len(result['files']) == 1
                        path = Path(result['files'][0])
                        webp_data = path.read_bytes()
                        assert path.suffix == '.webp' and webp_data[:4] == b'RIFF' and webp_data[8:12] == b'WEBP'
                    avif_mcp = good('export_image', {'path': str(image), 'recipe': 'AVIF smoke', 'folder': str(root/'avif-mcp')})
                    avif_cli = cli('export', str(image), '--recipe', 'AVIF smoke', '--to', str(root/'avif-cli'))
                    for result in (avif_mcp, avif_cli):
                        assert len(result['files']) == 1
                        path = Path(result['files'][0])
                        assert path.suffix == '.avif' and path.read_bytes()[4:12] == b'ftypavif'
                    jxl_mcp = good('export_image', {'path': str(image), 'recipe': 'JPEG XL smoke', 'folder': str(root/'jxl-mcp')})
                    jxl_cli = cli('export', str(image), '--recipe', 'JPEG XL smoke', '--to', str(root/'jxl-cli'))
                    for result in (jxl_mcp, jxl_cli):
                        assert len(result['files']) == 1
                        path = Path(result['files'][0])
                        assert path.suffix == '.jxl' and path.read_bytes()[:12] == b'\0\0\0\x0cJXL \r\n\x87\n'
                    exr_mcp = good('export_image', {'path': str(image), 'recipe': 'EXR smoke', 'folder': str(root/'exr-mcp')})
                    exr_cli = cli('export', str(image), '--recipe', 'EXR smoke', '--to', str(root/'exr-cli'))
                    for result in (exr_mcp, exr_cli):
                        assert len(result['files']) == 1
                        path = Path(result['files'][0])
                        assert path.suffix == '.exr' and path.read_bytes()[:4] == bytes.fromhex('762f3101')
                finally:
                    recipes.unlink()
                assert sidecar.read_bytes() == linear_bytes
                check_local_grade(image, cli, good)
                check_composite_masks(image, cli, good)
                sidecar.write_bytes(linear_bytes)
                check_pinned_profiles(data, resources, sidecar, root, image, cli, tool, good)
                sidecar.write_bytes(saved)
                good('process_image',{'path':str(image),'preview':False})
                measured=good('measure_latitude',{'path':str(image)});assert 'medium'in measured and 'fit'in measured
                good('place_scene',{'path':str(image),'highlight':0,'shadow':0,'preview':False})
                an=good('analyze_image',{'path':str(image),'long_edge':128})
                assert an['analytics']['meanLuma']>0 and 'p50' in an['analytics']['lumaPercentiles'],an
                cmp=good('compare_preview',{'path':str(image),'patch':{'adjustments':{'exposure':1.25}},'long_edge':128,'preview':False})
                assert cmp['candidate']['analytics']['meanLuma']>cmp['baseline']['analytics']['meanLuma'],cmp
                assert good('get_edit',{'path':str(image)})['adjustments']['exposure']==.25
                preview=root/'预览.jpg';good('preview_image',{'path':str(image),'output':str(preview),'long_edge':128});assert preview.read_bytes()[:2]==b'\xff\xd8'
                before=preview.read_bytes();assert tool('preview_image',{'path':str(image),'output':str(preview)})['isError'];assert preview.read_bytes()==before
                export=good('export_image',{'path':str(image),'folder':str(root/'导出')});assert len(export['files'])==1 and Path(export['files'][0]).is_file()
                assert export['registration']['state'] == 'not_applicable'
                assert export['readBack']['export'] == export['export']['readBack']
                assert export['readBack']['export']['state'] == 'verified'
                assert 'contentStatus' not in export['readBack']['export']
                assert 'contentSha256' not in export['outcome']
                pair=root/'半格.spektrapair'
                recipe={'schemaVersion':1,'folder':str(root),'left':{'path':str(image)},'right':None,'spacingMM':1,'onStrip':False,'turned':False}
                pair.write_text(json.dumps(recipe),encoding='utf-8')
                good('get_edit',{'path':str(pair)})
                partial=good('describe_image',{'path':str(pair)});assert partial['pair_info']['left']['available']
                assert tool('preview_image',{'path':str(pair),'output':str(root/'partial.jpg')})['isError']
                recipe['right']={'path':str(image)};pair.write_text(json.dumps(recipe),encoding='utf-8')
                good('preview_image',{'path':str(pair),'output':str(root/'pair.jpg'),'long_edge':128})
                for index,source in enumerate(extra_inputs):
                    info=good('describe_image',{'path':str(source)});assert info['width']>0 and info['height']>0
                    good('preview_image',{'path':str(source),'output':str(root/f'extra-{index}.jpg'),'long_edge':128})
                # Another process's lease is refused; killing that process releases it.
                f=Lines([str(app_exe),'--agent-files'],env,log);assert f.send('begin')['ok']
                assert tool('get_edit',{'path':str(image)})['isError'];f.p.kill();f.p.wait(timeout=10)
                assert good('get_edit',{'path':str(image)})['adjustments']['exposure']==.25
                good('reset_edit',{'path':str(image),'preview':False})
                reset=good('get_edit',{'path':str(image)})
                assert reset['adjustments']['exposure']==0 and reset['decode']==old['decode']
                check_projects(root, cli, good, tool)
                access.write_text('{"enabled":false}');assert tool('get_edit',{'path':str(image)})['isError']
                assert tool('list_projects')['isError']
            finally:
                m.stop()
        assert hashlib.sha256(image.read_bytes()).hexdigest()==digest
        assert list(root.glob('*.spektra.json'))==[],'Agent wrote sidecar beside photograph'
        assert old['decode']==edited['decode']
    print(f'Agent actual CLI/MCP: opt-in/revocation, preferences, schemas, sidecars, Process/Fit, preview/export, exact profile pins, complete/partial pairs, {len(extra_inputs)} extra input formats, Unicode paths, source protection and killed-process lease recovery PASS')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--app',type=Path,required=True);p.add_argument('--host',type=Path,required=True);p.add_argument('--resources',type=Path,required=True);p.add_argument('--agents',type=Path,default=None);p.add_argument('--exe',type=Path,default=None);p.add_argument('--extra-input',type=Path,action='append',default=[])
    runtime=p.add_mutually_exclusive_group()
    runtime.add_argument('--native',action='store_true',help='Use the development Rust entry point.')
    runtime.add_argument('--launcher',type=Path,help='Use the installed CLI and discover its bundled engine.')
    a=p.parse_args()
    run(a.app,a.host,a.resources,a.agents,a.exe,a.extra_input,a.native,a.launcher)
