"""Test-only overlays. Build in a fresh external directory, never patch the application."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import overlap_probe as original

ROOT = original.MAIN.parents[2]
PINS = {
    "engine/host/rpc_transport.cpp": "00196b103c8efce37628cf62c126c37e7ae91b76",
    "engine/src/pipeline/view_process.cpp": "ab687c76593d5ae954dd57a5eceb814de9cd3ea9",
    "desktop/src-tauri/src/host.rs": "3e50bb80f5369994a4fd9ba4e6790093b8ed2b66",
    "desktop/src-tauri/src/lib.rs": "08292c402722726e20068eb13dce347d286fc9b2",
    "desktop/src-tauri/src/frame_cache.rs": "e0c6a4d11dcd5be17c6355263ef1d2f766d18a6d",
}


def pinned(name):
    data = (ROOT / name).read_text(encoding="utf8").encode()
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != PINS[name]:
        raise ValueError("review attribution source drift: " + name)
    return data.decode()


def edit(text, pairs):
    for anchor, replacement in pairs:
        if text.count(anchor) != 1:
            raise ValueError("anchor drift: " + anchor)
        text = text.replace(anchor, replacement)
    return text


# One writer per RPC slot. Queue mutex transfers ownership from reader to worker.
# GPU writes have their own cursor (one Vulkan worker). No I/O on the timed path.
DECL = """
using AtWord = unsigned long long;
AtWord* at_slot(unsigned);
AtWord at_clock();
void at_tick(AtWord,AtWord,AtWord,double,AtWord,AtWord,AtWord,AtWord);
"""
MAPPING = r"""
#include <windows.h>
#include <chrono>
AtWord* at_slot(unsigned id) {
    static auto* base = [] {
        auto h = OpenFileMappingA(FILE_MAP_WRITE, FALSE, std::getenv("CR_ATTR_MAP"));
        if (!h) std::abort();
        auto* p = static_cast<AtWord*>(MapViewOfFile(h,FILE_MAP_WRITE,0,0,8192*32*8));
        CloseHandle(h);
        if (!p) std::abort();
        return p;
    }();
    if (id >= 8192) std::abort();
    return base + id*32;
}
AtWord at_clock() {
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
void at_tick(AtWord tag,AtWord pixels,AtWord bits,double period,AtWord a,AtWord b,AtWord vendor,AtWord device) {
    static unsigned seq=0;
    if (++seq >= 8192) std::abort();
    auto* t = at_slot(seq)+24;
    if (period != 1.0) std::abort(); // pinned reference device
    t[0]=tag; t[1]=pixels; t[2]=bits; t[3]=1; t[4]=a; t[5]=b; t[6]=vendor; t[7]=device;
    MemoryBarrier();
    at_slot(0)[24]=seq;
}
"""


def rpc():
    return (
        DECL
        + edit(
            pinned("engine/host/rpc_transport.cpp"),
            [
                ("spk::Json header;", "auto begin=at_clock(); spk::Json header;"),
                ("request.id = uint32_t", "auto parsed=at_clock(); request.id = uint32_t"),
                (
                    "return RequestStatus::Ready;",
                    """
        if (request.method=="render_view") {
            auto* t=at_slot(request.id);
            if (!request.id || t[0]) std::abort();
            t[0]=begin; t[1]=parsed; t[2]=at_clock();
        }
        return RequestStatus::Ready;""",
                ),
            ],
        )
        + MAPPING
    )


def gpu():
    old = original.READ
    new = (
        old[: old.index("uint32_t n = 0;")]
        + """
            if (!at_bits_) {
                uint32_t n = 0;
                vkGetPhysicalDeviceQueueFamilyProperties(physical_, &n, nullptr);
                std::vector<VkQueueFamilyProperties> props(n);
                vkGetPhysicalDeviceQueueFamilyProperties(physical_, &n, props.data());
                at_bits_ = props.at(queue_family_).timestampValidBits;
                vkGetPhysicalDeviceProperties(physical_, &at_props_);
            }
            at_tick(probe_id_,probe_pixels_,at_bits_,at_props_.limits.timestampPeriod,
                    t[0],t[2],at_props_.vendorID,at_props_.deviceID);
        }
"""
    )
    return DECL + edit(
        original.overlay(),
        [
            (old, new),
            (
                "VkQueryPool probe_{};",
                "VkQueryPool probe_{}; uint32_t at_bits_{}; VkPhysicalDeviceProperties at_props_{};",
            ),
        ],
    )


def host():
    pinned("engine/src/pipeline/view_process.cpp")
    marks = [
        (3, "g_queue.push_back(std::move(q));"),
        (4, "g_queue.pop_front();"),
        (5, "g.apply_profile_roots(q.params);"),
        (
            6,
            "auto req = view_request(g, q.params, false, s->process_version);\n    bind_look_lut(req, q.params, q.payload);\n    const std::string requested_format",
        ),
        (7, "const std::vector<spkhost::LocalLayer> local_layers = local_layers_or_throw(q.params);"),
        (8, "if (req.no_film && (s->pair_source"),
        (9, "const auto [subject_layout, subject_source, gpu_local] = prepare_view_local"),
        (10, "// Check cancellation after subject segmentation"),
        (11, "if (!spk::view::render(s->handle, req, v, error))"),
        (12, "log_node_timings(s->handle);\n    g.check_cancelled();\n    if (!v.used_pixel_sink"),
        (13, 'r.set("optical_dodge_burn", optical_print_exposure_json(optical));\n    return r;'),
    ]
    src = original.host_overlay()
    # Restrict inner edits to the render_view handler, never a similar export path.
    start, end = src.index("Json m_render_view("), src.index("Json m_render_source(")
    body = src[start:end]
    for index, anchor in marks[3:]:
        more = ""
        if index == 13:
            more = """
            auto *a = at_slot(q.id);
            a[14]=q.params.at("generation").as_double(0);
            a[15]=req.tier=="live"?1:req.tier=="full"?2:0;
            a[16]=::overlap_id;
            a[17]=v.local_ms*1000+0.5; a[18]=v.view_ms*1000+0.5;
            a[19]=v.pack_ms*1000+0.5; a[20]=v.readback_ms*1000+0.5;
            a[21]=v.print_cached; a[22]=gpu_local;
            """
        body = edit(body, [(anchor, f"at_slot(q.id)[{index}]=at_clock();\n" + more + anchor)])
    src = src[:start] + body + src[end:]
    return DECL + edit(
        src,
        [
            (anchor, f'if(q.method=="render_view") at_slot(q.id)[{i}]=at_clock();\n' + anchor)
            for i, anchor in marks[:3]
        ],
    )


def rust_host():
    # Keep the original serde_json json! macro (including its Value copy).
    anchor = (
        'let frame = framing::encode(&json!({"id": id, "method": method, "params": params}), &payload);'
    )
    return edit(
        pinned("desktop/src-tauri/src/host.rs"),
        [
            (
                anchor,
                """
        let at0=Instant::now();
        let at_header=json!({"id": id, "method": method, "params": params});
        let at1=Instant::now();
        let frame=framing::encode(&at_header,&payload);
        drop(at_header);
        let at2=Instant::now();
        let at3;""",
            ),
            (
                "generation = conn.generation;\n            // Capture",
                "generation = conn.generation; at3=Instant::now();\n            // Capture",
            ),
            (
                "Ok(Ok(reply)) => reply,",
                """Ok(Ok(mut reply)) => {
            let end=Instant::now();
            if method=="render_view" {
                if let Ok((ref mut header,_))=reply {
                    if header["ok"]==json!(true) {
                        header["result"]["_rpc"]=json!([id,frame.len(),at1.duration_since(at0).as_micros(),
                            at2.duration_since(at1).as_micros(), at3.duration_since(at2).as_micros(),
                            end.duration_since(at3).as_micros(),at3.duration_since(at0).as_micros()]);
                    }
                }
            }
            reply
        },""",
            ),
        ],
    )


def rust_lib():
    return edit(
        pinned("desktop/src-tauri/src/lib.rs"),
        [
            (
                "let req_params = params.clone();\n    let reply = state.host.request(&method, params, Vec::new(), timeout_of(timeout_ms), lease).await;",
                """let begin=std::time::Instant::now();
    let req_params = params.clone();
    let copied=std::time::Instant::now();
    let mut reply = state.host.request(&method, params, Vec::new(), timeout_of(timeout_ms), lease).await;
    if method=="render_view" {
        if let Ok((ref mut h,_))=reply {
            if h["ok"]==json!(true) {
                h["result"]["_cmd"]=json!([copied.duration_since(begin).as_micros(),begin.elapsed().as_micros()]);
            }
        }
    }""",
            ),
        ],
    )


def desktop_identity(root):
    return {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest()
        for name in ("clearroll.exe", "WebView2Loader.dll")
    }


def build(out):
    original.build_probe(out / "build", out / "tagged", gpu=gpu, host=host, rpc=rpc)
    copy = out / "overlay"
    copy.mkdir()
    paths = [
        "desktop/src-tauri",
        "desktop/agent",
        "desktop/package.json",
        "license",
        "assets/FilmStocks/StockCatalog.json",
        "engine/resources/io/sRGB.icc",
    ]
    for name in subprocess.check_output(
        ["git", "ls-files", "--", *paths], text=True, cwd=ROOT, timeout=30
    ).splitlines():
        dest = copy / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / name, dest)
    for name, source in (("host", rust_host), ("lib", rust_lib)):
        (copy / f"desktop/src-tauri/src/{name}.rs").write_text(source(), encoding="utf8")
    pinned("desktop/src-tauri/src/frame_cache.rs")
    # Use this task's own offline target directory. Preserve the unmodified executable first.
    plain = out / "plain"
    plain.mkdir()
    baseline = desktop_identity(out / "cargo/debug")
    for name in ("clearroll.exe", "WebView2Loader.dll"):
        shutil.copyfile(out / "cargo/debug" / name, plain / name)
    if desktop_identity(plain) != baseline:
        raise ValueError("plain binary drift")
    subprocess.run(
        [
            "cargo",
            "build",
            "--offline",
            "--locked",
            "--manifest-path",
            str(copy / "desktop/src-tauri/Cargo.toml"),
            "--bin",
            "clearroll",
            "-j",
            "5",
        ],
        env=dict(os.environ, CARGO_TARGET_DIR=str(out / "cargo"), CARGO_PROFILE_DEV_DEBUG="0"),
        cwd=ROOT,
        timeout=900,
        check=True,
    )
    with (out / "desktop-pins.json").open("x", encoding="utf8") as f:
        json.dump([baseline, desktop_identity(out / "cargo/debug")], f)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve(strict=True))
