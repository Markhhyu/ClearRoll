"""Produce two translation units for an isolated research build. Never edits the input tree."""

from pathlib import Path

HEAD = """#include <cstdio>
#include <cstdlib>
#include <cstring>
"""

ROUTE = r"""
    const auto record_bayer = [&](bool ok, const char *kernel) {
        if (ok) if (auto path = std::getenv("RAW01_OBS")) {
            auto f = std::fopen(path, "a");
            if (!f) return false;
            const int n = std::fprintf(f,"%d %d %s %d %d %u %u %u %u %d %d %a %a %a %a %a %a %a %a %a %a %a %a %a\n",
              int(ok), int(process_version), kernel, int(bayer.half_size), int(headroom),
              bayer.src_w,bayer.src_h,bayer.out_w,bayer.out_h,int(bayer.flip),int(bayer.chroma_mode),
              p[0],p[1],p[2],p[3],p[4],p[5],p[6],p[7],p[17],p[18],p[19],p[20],p[21]);
            return std::fclose(f) == 0 && n > 0;
        }
        return ok;
    };
"""

# Change the chosen transform, leaving actual export intent, geometry, output and packing intact.
CHOICE = r"""
    const char *arm = std::getenv("RAW01C_ARM");
    bool delivery = request.export_intent || working_linear;
    if (arm) {
        if (working_linear || !request.no_film || request.proof_long_edge ||
            request.target_space != "sRGB" ||
            (std::strcmp(arm, "off") && std::strcmp(arm, "on"))) {
            error = "invalid research arm";
            return false;
        }
        delivery = !std::strcmp(arm, "on");
    }
    if (delivery) {"""

# This is the actual linear target buffer following the source decode and matrix.
# First draw creates a private local reference. All later draws must match every byte.
CHECK = r"""
            if (auto path = std::getenv("RAW01C_REFERENCE")) {
                if (req.proof_long_edge || req.target_space != "sRGB" || !req.no_film ||
                    transform.at("source_color_space").as_string() != "ProPhoto RGB") return false;
                std::vector<unsigned char> raw(current.bytes());
                if (!gpu->flush(error) || !gpu->read(current.buf.get(),0,raw.data(),raw.size(),error)) return false;
                if (auto f = std::fopen(path, "rb")) {
                    unsigned char block[32768];
                    size_t pos = 0;
                    while (pos < raw.size()) {
                        size_t n = std::min(sizeof(block), raw.size() - pos);
                        if (std::fread(block,1,n,f) != n || std::memcmp(block,raw.data()+pos,n)) break;
                        pos += n;
                    }
                    const bool same = pos == raw.size() && std::fgetc(f) == EOF && !std::ferror(f);
                    std::fclose(f);
                    if (!same) { error="linear input mismatch"; return false; }
                } else {
                    if (!std::getenv("RAW01C_SEED")) return false;
                    auto out = std::fopen(path,"wbx");
                    if (!out) return false;
                    const auto n = std::fwrite(raw.data(),1,raw.size(),out);
                    if (std::fclose(out) || n != raw.size()) return false;
                }
                input_verified = true;
            }
            observed = true;
            use_shoulder = gc.at("lightness_compression_active").as_bool();
"""

RECEIPT = r"""
        if (auto path = std::getenv("RAW01C_RECEIPT")) {
            auto f = std::fopen(path,"a");
            if (!f) return false;
            int n = std::fprintf(f,"%d %d %d %d %d %d %d %d %u %u\n",
                int(req.export_intent),int(working_linear),int(req.no_film),int(req.proof_long_edge!=0),
                int(observed),int(input_verified),int(cam_dispatched),int(use_shoulder),w,h);
            if (std::fclose(f) || n <= 0) return false;
        }
"""


def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError("unexpected research baseline")
    return text.replace(before, after)


def instrument(engine, view):
    start = "    if (use_rcd) {\n        return dispatch_bayer_rcd"
    engine = once(engine, start, ROUTE + start.replace("return ", "return record_bayer("))
    end = "p_buf, headroom, out_rgb, error);"
    engine = once(engine, end, end[:-1] + ', "RCD");')
    start = 'return gpu->dispatch("spk_bayer_demosaic",'
    engine = once(engine, start, start.replace("return ", "return record_bayer("))
    end = "pixels, error) &&\n           gpu->flush(error);\n}\n#endif"
    engine = once(engine, end, end.replace('flush(error);', 'flush(error), bayer.half_size ? "half" : "Malvar");'))
    engine = once(engine, "    if (request.export_intent || working_linear) {", CHOICE)
    start = "        auto convert=[&]"
    view = once(view, start, "        bool observed=false, input_verified=false, cam_dispatched=false, "
                "use_shoulder=false;\n" + start)
    start = '            const Json& gc=transform.at("gamut_compress");'
    view = once(view, start, start + CHECK)
    end = '"spk_cam16ucs_compress",args,count,error)||!gpu->node_barrier(error))return false;'
    view = once(view, end, end + "\n                cam_dispatched=true;")
    start = "convert(transform,req.export_intent||working_linear,working_linear)"
    view = once(view, start, 'convert(transform,std::getenv("RAW01C_ARM")||req.export_intent||working_linear,working_linear)')
    end = "        if(!gpu->flush(error))return false;"
    view = once(view, end, end + RECEIPT)
    return HEAD + engine, HEAD + view


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fresh_dir", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3] / "src/pipeline"
    names = ("engine.cpp", "view_process.cpp")
    sources = instrument(*((root / name).read_text(encoding="utf-8") for name in names))
    args.fresh_dir.mkdir()
    for file, data in zip(names, sources, strict=True):
        (args.fresh_dir / file).write_text(data, encoding="utf-8")
