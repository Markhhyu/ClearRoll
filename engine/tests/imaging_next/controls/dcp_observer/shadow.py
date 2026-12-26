"""Emit seven observer translation units into a *new* external directory.

The two LibRaw inputs belong to the existing 0.22.3 build with the project's
overlay already applied. Do not write to either source root.
"""

import hashlib
import json
import sys
from pathlib import Path

FILES = {
    "io": ["engine/host/image_io.cpp", "5295b33617772303e29ec299fd8c901d88431b47ab5d33029bea6231d067b380"],
    "host": [
        "engine/host/session_handlers.cpp",
        "d8b269c22b86b319f6ae7f82f3f0726f165e2f431944a40c5ae351fad7d77d7e",
    ],
    "prof": [
        "engine/host/camera_profile.cpp",
        "4a1473ceb476dcba78e08c02dec37d5fa9864a0f4232a4eae91b480510013532",
    ],
    "eng": [
        "engine/src/pipeline/engine.cpp",
        "3ff5cf7f5d1f70e7e01e86d381d0e32185a757a2a377e312b66f05f3f3469090",
    ],
    "dec": [
        "engine/src/io/raw_decoder.cpp",
        "92484e496088e3cdc95ce907d8234ad4d47622d653f2a267b3a151d7f2c3b40e",
    ],
    "lib": [
        "src/postprocessing/dcraw_process.cpp",
        "6b50457c0267d3beda5155f661f05f6ad72e6e1f1d2c9013651aa068ce6db365",
    ],
    "ahd": [
        "src/demosaic/ahd_demosaic.cpp",
        "5445b43a06543f2117cc3a0123e14c7b136cdc7fd92dc64d9af63671a66a6688",
    ],
}
HERE = Path(__file__).resolve().parent
MARK = " // RAW04 fixture"


def require(test, label):
    if not test:
        raise ValueError(label)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def wrap(data):
    """Insert statements around fixed lines without rewriting production lines."""
    original = data.decode("utf8")
    crlf = "\r\n" in original
    nl = "\r\n" if crlf else "\n"
    return original, nl


def injected(name, data):
    require(digest(data) == FILES[name][1], "source drift: " + name)
    original, nl = wrap(data)
    base = original.splitlines(keepends=True)
    require(MARK not in original and all(p.endswith("\n") for p in base[:-1]), "unexpected source")
    before = {}
    after = {}

    def insert(line, anchor, op, *, post=False):
        require(1 <= line <= len(base) and anchor in base[line - 1], f"{name}:{line} unexpected line")
        dest = after if post else before
        dest.setdefault(line, []).extend(op.splitlines())

    insert(1, "", '#include "trace.hpp"')
    if name == "lib":
        # After the upstream call returns, including both distinct AHD branches.
        paths = [
            (172, "interpolate_bayer_cb", "callback_bayer"),
            (174, "interpolate_xtrans_cb", "callback_xtrans"),
            (176, "lin_interpolate", "linear"),
            (178, "vng_interpolate", "vng"),
            (180, "ppg_interpolate", "ppg"),
            (184, "xtrans_interpolate", "xtrans"),
            (187, "ahd_interpolate", "ahd"),
            (189, "dcb(", "dcb"),
            (192, "dht_interpolate", "dht"),
            (194, "aahd_interpolate", "aahd"),
            (198, "ahd_interpolate", "fallback_ahd"),
        ]
        for line, anchor, label in paths:
            insert(line, anchor, "        {")
            insert(line, anchor, '        ::raw04::interpolation("' + label + '"); }', post=True)
    elif name == "ahd":
        (line,) = [
            i
            for i, p in enumerate(base, 1)
            if "ahd_interpolate_combine_homogeneous_pixels(top, left, rgb, homo);" in p
        ]
        insert(line, "homogeneous_pixels", "            ::raw04::hit(::raw04::Hit::Tile);", post=True)
    elif name == "io":
        insert(923, "if (!apply_lens_opcodes(", "                ::raw04::hit(::raw04::Hit::Opcodes);")
        insert(940, "prepared = &loaded;", "            ::raw04::hit(::raw04::Hit::Lazy);", post=True)
        insert(1059, "if (!apply_dual_calibration(", "            ::raw04::hit(::raw04::Hit::Dual);")
        insert(
            1072,
            "if (!apply_decode_sidecars(",
            '        ::raw04::bytes("pre",out.rgb.data(),out.rgb.size());',
        )
        insert(
            1072,
            "if (!apply_decode_sidecars(",
            '        ::raw04::bytes("post",out.rgb.data(),out.rgb.size());',
            post=True,
        )
        insert(1074, "!correct_lens(", "            (::raw04::hit(::raw04::Hit::Lens), true) &&")
    elif name == "prof":
        insert(
            767, "prepared = prepare_tables", "    ::raw04::prepared(prepared.changes_pixels());", post=True
        )
        insert(
            789,
            "const auto look_view",
            '    if(look_view.data) ::raw04::bytes("look", look_view.data,prepared.look.data.size());',
            post=True,
        )
        for i, key in ((805, "Hue"), (806, "Look")):
            # Observer and call read the very same const, non-mutating view.
            field = key.lower() + "_view.data"
            insert(i, field, f"        if({field}) ::raw04::hit(::raw04::Hit::{key});", post=True)
    elif name == "dec":
        for i in (613, 804):
            insert(i, "!libraw_ok(process_status", "        ::raw04::hit(::raw04::Hit::Cpu);", post=True)
    elif name == "eng":
        # Capture CPU-side arguments only if upload returned a valid buffer.
        insert(
            1102,
            "if (!p_buf) return false;",
            "    ::raw04::upload(p,use_rcd?22:18,bayer.flip,bayer.cfa_packed);",
            post=True,
        )
        # Count only successfully submitted RCD passes. Require flush as well.
        insert(
            1034,
            "return false;",
            '            ::raw04::dispatch(guide ? "spk_bayer_highlights_guided" : "spk_bayer_highlights");',
            post=True,
        )
        insert(1050, "return gpu->dispatch(kernel, args", "            return ::raw04::dispatched([&](){")
        insert(1050, "return gpu->dispatch(kernel, args", "            }(),kernel);", post=True)
        insert(1068, "error)) return false;", "            ::raw04::dispatch(kernel);", post=True)
        insert(1105, "return dispatch_bayer_rcd(", "        const bool done = [&](){")
        insert(
            1105,
            "return dispatch_bayer_rcd(",
            "        }();\n        if(done) ::raw04::hit(::raw04::Hit::Rcd);\n        return done;",
            post=True,
        )
        insert(1113, 'return gpu->dispatch("spk_bayer_demosaic"', "    const bool done = [&](){")
        insert(
            1117,
            "gpu->flush(error);",
            "    }();\n    if(done) ::raw04::hit(::raw04::Hit::Malvar);\n    return done;",
            post=True,
        )
    elif name == "host":
        insert(
            553,
            "decode_frame_staged_impl(",
            "    ::raw04::stage(path.filename().string().c_str());",
            post=True,
        )
        insert(
            575,
            'throw HostError{"unsupported", probe_err};',
            "            ::raw04::hit(::raw04::Hit::Staged);",
            post=True,
        )
        insert(
            1043,
            "handle = spk::view::open_bayer(",
            "        ::raw04::bayer(bayer_raw.wb_norm.data(), input.camera_to_output.data(), input.half_size,input.headroom);\n"
            "        ::raw04::parameters(input.black.data(), input.scale.data(), input.white.data(), input.exposure_restore, input.flip, input.cfa.data());",
        )
        insert(
            1055,
            "handle = engine_open(",
            '        ::raw04::bytes("upload",staged.decoded.frame.rgb.data(),staged.decoded.frame.rgb.size());',
        )
        insert(1057, "if (staged.gpu_lens", "        ::raw04::hit(::raw04::Hit::Lens);", post=True)
        send = """    if (!s->raw_metadata) throw HostError{"engine_error","missing synthetic metadata"};
    ::raw04::installed(s->source_revision,gpu_demosaic_enabled(),spk::view::has_bayer(s->handle),
        int(process_version),s->width,s->height,s->decode.half_size,s->decode.raw_mode=="headroom",
        s->decode.camera_profile_path.c_str(),s->raw_metadata->post_scale_pre_mul.data(),
        s->raw_metadata->camera_to_output.data(),s->raw_metadata->process_warnings);"""
        for i in (1217, 1493):
            insert(i, "return open_reply(", send)
        insert(
            1499,
            "auto reply = redecode_session(",
            "    const auto start04=::raw04::checkpoint(session->source_revision);\n    try {",
        )
        insert(
            1501,
            "return reply;",
            '    } catch(const HostError& exc04){\n        if(exc04.code=="not_found") ::raw04::missing(start04,session->source_revision);\n        throw;\n    }',
            post=True,
        )
    else:
        raise ValueError("unknown unit")

    def marked(lines):
        return "".join(p + MARK + nl for p in lines)

    def build():
        for i, line in enumerate(base, 1):
            yield marked(before.get(i, ()))
            yield line
            yield marked(after.get(i, ()))

    changed = "".join(build())
    stripped = "".join(p for p in changed.splitlines(keepends=True) if not p.rstrip("\r\n").endswith(MARK))
    require(stripped == original, "unexpected source edit")
    return changed.encode("utf-8")


def emit(repository, libraw, dest):
    require(not dest.exists() and not dest.is_symlink() and dest.parent.is_dir(), "fresh output")
    for parent in (repository, libraw, HERE):
        require(
            parent.is_dir() and not dest.resolve().is_relative_to(parent.resolve()),
            "outside both source trees",
        )
    sources = {}
    manifest = {}
    for k, (filename, expected) in FILES.items():
        root = libraw if k in ("lib", "ahd") else repository
        original = root / filename
        require(original.resolve() == original and original.is_file(), "input path")
        data = original.read_bytes()
        patched = injected(k, data)
        sources[k + ".cpp"] = patched
        manifest[k] = [expected, digest(patched)]
    for key in ("trace.cpp", "trace.hpp"):
        sources[key] = (HERE / key).read_bytes()
        manifest[key] = [digest(sources[key])]
    dest.mkdir()
    for key, value in sources.items():
        with (dest / key).open("xb") as stream:
            stream.write(value)
    with (dest / "manifest.json").open("x", encoding="ascii") as stream:
        json.dump(manifest, stream, sort_keys=True)
    return manifest


if __name__ == "__main__":
    require(len(sys.argv) == 4, "need repository root, LibRaw root and external output")
    print(json.dumps(emit(*(Path(p).resolve() for p in sys.argv[1:])), sort_keys=True))
