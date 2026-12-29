"""Materialize the fixed M in the hosted job. No product checkout is writable by design."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import zipfile
import zlib
import struct

HERE = Path(__file__).resolve().parent
M = '05eefb824f9434b69534556ddb327e7a4730f79e'
PACK = 'org.example.white-route'
PAYLOAD = {'A': '7fc421c1698b5e5d40b140377a7179b3bb6b640fcd7daabccd4c7b3d9b667593',
           'B': 'a6a044c40c72481d135cde23d85fa73aadb0081d6b6d084ff01cb5ea7fb0d015'}
SETUP = 'engine/src/core/setup_cache.cpp'


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(file, value):
    with file.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def workspace():
    env = os.environ
    require(env.get('GITHUB_ACTIONS') == 'true' and env.get('RUNNER_ENVIRONMENT') == 'github-hosted'
            and env.get('GITHUB_RUN_ATTEMPT') == '1' and env.get('GITHUB_EVENT_NAME') == 'pull_request'
            and env.get('GITHUB_BASE_REF') == 'research/imaging-next'
            and env.get('GITHUB_HEAD_REF') == 'Markhhyu/cr-r4-r3-948f', 'hosted PR only')
    root = Path(env['RUNNER_TEMP']) / 'white-desktop'
    require(root.is_absolute() and root.resolve() == root, 'runner temp')
    return root


def inputs(source, folder):
    folder.mkdir()
    data = (source / 'engine/resources/profiles/kodak_vision3_50d.json').read_bytes()
    a = data.replace(b'"stock": "kodak_vision3_50d"', b'"stock": "custom"')
    b = a.replace(b'"reference_illuminant": "D55"', b'"reference_illuminant": "D65"')
    require({'A': sha(a), 'B': sha(b)} == PAYLOAD, 'different public payload')
    for label, version, payload in [('A', '1.0.0', a), ('conflict', '1.0.0', b), ('B', '2.0.0', b)]:
        rel = 'files/custom.json'
        manifest = dict(schemaVersion=1, id=PACK, name='White route study', kind='profile', version=version,
                        app='>=4 <5', license='CC-BY-SA-4.0', author={'name': 'ClearRoll study'},
                        description='Synthetic stock from the bundled 50D profile by Andrea Volpato.',
                        provenance=dict(source='https://github.com/andreavolpato/spektrafilm',
                                        status='estimated', method='Rename to custom, use D55 or D65.'),
                        files=[dict(path=rel, sha256=sha(payload), size=len(payload))])
        with zipfile.ZipFile(folder / (label + '.zip'), 'x') as archive:
            for name, content in [('manifest.json', json.dumps(manifest).encode()), (rel, payload)]:
                archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content, zipfile.ZIP_DEFLATED)

    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))

    w, h = 1104, 72
    pixels = b''.join(b'\0' + bytes(u for x in range(w) for u in (
        25 + x * 201 // w, 34 + y * 177 // h, 36 + (x // 7 + y) % 175)) for y in range(h))
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
           + chunk(b'sRGB', b'\0') + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))
    for name in ('A', 'A2', 'B', 'B2'):
        (folder / (name + '.png')).write_bytes(png)


RUST = r'''
#[tauri::command]
fn r3_args() -> Value {
    assert!(test_bridge_enabled());
    json!({"input": std::env::var("R3_INPUT").unwrap(), "folder": std::env::var("R3_EVIDENCE").unwrap(),
           "seq": std::env::var("R3_SEQUENCE").unwrap()})
}

#[tauri::command]
fn r3_note(line: String) {
    assert!(test_bridge_enabled() && line.len() < 4_194_304);
    let data: Value = serde_json::from_str(&line).unwrap();
    if matches!(data["event"].as_str(), Some("installed" | "reject")) {
        let index = test_data_root().unwrap().join("data/Packs/index.json");
        println!("R3INDEX {}", serde_json::to_string(&std::fs::read_to_string(index).unwrap()).unwrap());
    }
    println!("R3NOTE {}", line);
}
'''


def once(text, anchor, replacement):
    require(text.count(anchor) == 1, 'missing or ambiguous ' + anchor)
    return text.replace(anchor, replacement)


def trace_setup(original):
    text = original
    for indent, kind in [(8, 'hit'), (4, 'build')]:
        target = '\n' + ' ' * indent + 'side = luts_.front().side;'
        text = once(text, target, target + '\n' + ' ' * indent +
                    f'r3trace::note("lut", this, film.info.stock, film.info.reference_illuminant, "{kind}", '
                    'out.get(), digest(out->data(), out->size()), r3trace::key_id(key));')
    return instrument(text)


def instrument(text):
    return (HERE / 'monitor.hpp').read_text() + '\n' + text


def observe(src, evidence):
    changes = {}

    def edit(rel, fn):
        file = src / rel
        old = file.read_text()
        new = fn(old)
        require(old != new, rel)
        changes[rel] = ''.join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), rel, rel))
        file.write_text(new)

    def cpp(file, changes):
        def transform(text):
            for anchor, note in changes:
                text = once(text, anchor, anchor + '\n    ' + note)
            return instrument(text)
        edit('engine/host/' + file + '.cpp', transform)

    cpp('main', [('g.engine = spk_engine_create(resources.c_str(), nullptr);',
                  'r3trace::note("boot", g.engine, int(g_pipeline_enabled));')])
    cpp('rpc_transport', [('request.method = header.at("method").as_string();', 'r3trace::note("in", text);'),
                          ('const auto text = header.dump();', 'r3trace::note("out", text);')])
    cpp('session_handlers', [('warm_print.empty() ? nullptr : warm_print.c_str(), &reply);',
                              '        r3trace::note("warm", q.id, reply ? reply : "null");')])
    cpp('export_handlers', [('host.apply_profile_roots(item.q.params);', 'r3trace::note("gpu", item.q.id);')])
    anchor = 'if (read_json(dir + "/" + stock + ".json", root, ignored)) return true;'
    edit('engine/src/core/profile.cpp', lambda text: instrument(once(
        text, anchor, anchor.replace('return true;', '{ r3trace::note("load", dir); return true; }'))))
    edit(SETUP, trace_setup)
    edit('desktop/src-tauri/src/lib.rs', lambda text: once(text, 'test_bridge_config,',
         'test_bridge_config, r3_note, r3_args,') + RUST)
    edit('desktop/src/state/sessionRuntime.ts', lambda text: once(
        text, 'const trace = image.trace;', 'const trace = image.trace;\n    r3Traces.set(image, traceId);')
        + '\nexport const r3Traces = new WeakMap();\n')
    edit('desktop/src/state/session.ts', lambda text: text + """
import { r3Traces } from './sessionRuntime';
export function r3Owner(f) {
  const owner = committedPrints.get(f);
  return owner && { ...owner, current: renderScheduler.current, traceId: r3Traces.get(f) };
}
""")
    anchor = '.__CLEARROLL_TEST__ = bridge;'
    edit('desktop/src/app/testBridge.ts', lambda text: once(text, anchor, anchor +
         '\n  void r3Drive(bridge, cfg);') + '\n' + (HERE / 'drive.ts').read_text())
    (evidence / 'observe.diff').write_text(''.join(changes.values()))
    write(evidence / 'observed.json', {p: sha((src / p).read_bytes()) for p in changes})


if __name__ == '__main__':
    work = workspace()
    source = work / 'm'
    evidence = work / 'original'
    repo = Path('build/white-reference').resolve()
    require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip() == M, 'M moved')
    source.mkdir()
    with subprocess.Popen(['git', 'archive', 'HEAD'], cwd=repo, stdout=subprocess.PIPE) as proc:
        subprocess.run(['tar', '-x', '-C', source], stdin=proc.stdout, check=True)
        require(proc.wait() == 0, 'archive')
    (work / 'original.cpp').write_bytes((source / SETUP).read_bytes())
    inputs(source, work / 'input')
    observe(source, evidence)
    write(evidence / 'seed.json', {p.name: sha(p.read_bytes()) for p in (work / 'input').iterdir()})
    print('Prepared pinned M export, public A/B, conflict and identical synthetic images')
