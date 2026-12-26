"""Add fixed-grid readback to a disposable RAW-03C probe. No product-tree writes."""
import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = Path('engine/src/pipeline')


def once(src, anchor, extra, *, before=False):
    if src.count(anchor) != 1:
        raise ValueError(f"anchor not unique: {anchor}")
    return src.replace(anchor, extra + '\n' + anchor if before else anchor + '\n' + extra)


def modify(name, src):
    if 'raw02e::' in src or 'trace_default.hpp' in src:
        raise ValueError("duplicate instrumentation")
    if name == 'engine.cpp':
        src = once(src, '            const size_t raw_samples = size_t(bi.width) * bi.height;',
                   '            if (!raw02e::mosaic(bi, upload_error)) { engine->gpu->end_frame(); g_error = upload_error; return nullptr; }')
        src = once(src, '    gpu::BufferRef p_buf = gpu->upload(p, (use_rcd ? 22 : 18) * sizeof(float), error);',
                   '    if (!raw02e::record("wb", p, 22, error)) return false;')
        src = once(src, '    if (no_film && working_linear) {',
                   '''    if (!raw02e::target("source").empty() &&
        (source.w != session->source.w || source.h != session->source.h)) {
        error = "raw02e: first request must use full source";
        return false;
    }
    if (!raw02e::target("source").empty()) {
        raw02e::full_w = source.w;
        raw02e::full_h = source.h;
    }
    if (!raw02e::grid(gpu, source, "source", error)) return false;''', before=True)
    elif name == 'pipeline.cpp':
        src = once(src, '    last_ae_ev_ = ev;',
                   '    if (raw02e::full(in) && !raw02e::record("ev", &ev, 1, error)) return false;')
        for stage, call, buf in [
            ('metered', 'auto_exposure(cur, next, error), cur', 'cur'),
            ('exposed', 'boost(cur, next, error), cur', 'cur'),
            ('halation', 'halation(std::move(cur), next, error), cur', 'cur'),
            ('negative', 'grain(in.cur, next, error), in.cur', 'in.cur'),
            ('xyz', 'scan_spectral(cur, next, error), cur', 'cur'),
            ('glare', 'glare(in.cur, next, error), in.cur', 'in.cur'),
            ('scanner', 'scanner_backend(cur, next, error), cur', 'cur'),
            ('edr', 'edr(cur, next, error), cur', 'cur'),
        ]:
            anchor = f'    SPK_NODE(advance_if_ok(node_{call}, next));'
            src = once(src, anchor, f'    if (!raw02e::grid(gpu_, {buf}, "{stage}", error)) return false;')
            if stage in ('metered', 'xyz', 'scanner'):
                tag = dict(metered='input', xyz='paper', scanner='unsharp')[stage]
                src = once(src, anchor, f'    if (!raw02e::grid(gpu_, cur, "{tag}", error)) return false;', before=True)
        src = once(src, '    if (scene_curve_wanted()) { SPK_NODE(advance_if_ok(node_scene_curve(cur, next, error), cur, next)); }',
                   '''    const unsigned active[] = {unsigned(scene_latitude_wanted()), unsigned(scene_curve_wanted()), unsigned(minilab_active_ && !dodge_burn_active_)};
    if ((raw02e::full(cur) && !raw02e::record("switches", active, 3, error)) ||
        !raw02e::grid(gpu_, cur, "base", error)) return false;''')
        src = once(src, '    SPK_NODE(advance_if_ok(node_scanner_blur(cur, next, error), cur, next));',
                   '    if (!raw02e::grid(gpu_, cur, "linear", error)) return false;', before=True)
    elif name == 'view_process.cpp':
        for image, stage in [('print', 'grade_in'), ('current', 'grade')]:
            src = once(src, f'                if(!raw03c::dump_image(gpu,{image},"{stage}",raw03c_extra.str(),error))return false;',
                       f'                if(!raw02e::grid(gpu,{image},"{stage}",error))return false;')
        src = once(src, '            const Json& gc=transform.at("gamut_compress");',
                   '            if(!raw02e::grid(gpu,current,"matrix",error))return false;')
        src = once(src, '        return true;\n        };\n        result.file_width=w;result.file_height=h;',
                   '        if(!raw02e::grid(gpu,current,"target",error))return false;', before=True)
    else:
        raise ValueError('unknown source')
    return '#include "trace_default.hpp"\n' + src


def apply(root):
    import sys
    sys.path.insert(0, str(HERE.parent / 'raw03c'))
    import raw03c_instrument as r
    root = root.absolute()
    r._reject_reparse_ancestors(root)
    r._reject_git_worktree(root)
    paths = [root / BASE / name for name in ('engine.cpp', 'view_process.cpp', 'pipeline.cpp')]
    dest = root / BASE / 'trace_default.hpp'
    for path in [*paths, dest]:
        r._reject_reparse_ancestors(path.parent)
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
            raise ValueError('unsafe source')
    if dest.exists() or 'raw03c::' not in paths[1].read_text(encoding='utf8'):
        raise ValueError('expected clean off-tree RAW-03C probe')
    updates = {p: modify(p.name, p.read_text(encoding='utf8')) for p in paths}
    dest.write_bytes((HERE / 'trace.hpp').read_bytes())
    for p, text in updates.items():
        p.write_text(text, encoding='utf8', newline='\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('probe', type=Path)
    apply(parser.parse_args().probe)
