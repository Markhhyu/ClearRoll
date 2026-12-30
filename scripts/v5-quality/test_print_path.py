"""Pinned source checks and an explicit CPU-only replay with a recording GPU double."""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest

import print_path as probe


def section(source, start, end):
    if source.count(start) != 1:
        raise ValueError("ambiguous product fragment")
    i = source.index(start)
    return source[i:source.index(end, i)]


def fixture(src):
    # Keep the product node bodies, argument lists, order, and barriers. Only
    # initialization, allocation, shader execution, and inputs are synthetic.
    cpp = src["pipeline/pipeline.cpp"]
    methods = ["node_minilab", "node_print_expose_develop", "node_enlarger_spectral",
               "node_print_exposure", "node_print_curves", "curve_interp", "spectral",
               "node_scan_spectral", "node_negative_hue"]
    body = "\n".join(section(cpp, "bool Pipeline::" + name + "(", "\n}") + "\n}" for name in methods)
    route = section(cpp, "    const Image negative = cur;", "    SPK_NODE(advance_if_ok(node_bw_correction")
    pack = section(src["core/printing.cpp"], "    double cc[3] = {params.enlarger.c_filter_neutral,",
                   "    color_enlarger(light, dichroics, cc, out.print_illuminant);")
    barrier = section(cpp, "#define SPK_NODE(call)", "\n\n")
    advance = section(cpp, "static bool advance_if_ok(", "\n}") + "\n}"
    recorded = section(src["gpu/vulkan_gpu.cpp"], "        if (auto* rp = r05path::active)", "\n")
    return (src[probe.EXTRA].removeprefix("#pragma once\n") + STUB.replace("/*dispatch*/", recorded)
            .replace("/*nodes*/", body.replace("Pipeline::", ""))
            .replace("/*barrier*/", barrier + "\n" + advance)
            .replace("/*cc*/", pack).replace("/*route*/", route))


STUB = r'''
#include <array>
#include <vector>
std::string_view fault;
namespace gpu {
int pool[256], used=0;
struct BufferRef {
    const void* handle=&pool[used++];
    const void* get() const {return handle;}
    explicit operator bool() const {return handle!=nullptr;}
};
struct Arg {
    const void* buffer;
    const void* bytes=nullptr;
    size_t size=0;
    static Arg buf(BufferRef b) {return {b.get()};}
    template<class T> static Arg inline_bytes(const T* ptr, size_t count) {
        return {nullptr, ptr, count*sizeof(T)};
    }
};
struct Recorder {
    unsigned call=0;
    BufferRef upload(const void*, size_t, std::string&) {return {};}
    bool is_sampled_lut(const void*) {return fault!="ssbo";}
    bool node_barrier(std::string&) {return fault!="barrier";}
    bool dispatch(std::string_view kernel, std::vector<Arg> args, size_t, std::string&) {
        // Replace a single argument by a distinct non-null binding. Preserve
        // argument count, kernel, variant and even the inline array size.
        const auto prefix="swap-"+std::to_string(call++)+"-";
        for (size_t i=0; i<args.size(); ++i) if (fault==prefix+std::to_string(i)) {
            if (args[i].buffer) args[i].buffer=&pool[255];
            else args[i].bytes=&pool[255];
        }
        if (fault=="lut" && kernel=="spk_minilab_image") args[9].buffer=nullptr;
        if (fault=="ixs" && kernel=="spk_print_expose_develop") args[3].buffer=nullptr;
        if (fault=="curve" && kernel=="spk_curves") args[3].buffer=nullptr;
        if (fault=="hue" && kernel=="spk_negative_hue") args[0].buffer=nullptr;
        if (fault=="skipped" && kernel=="spk_negative_hue") return true;
        if (fault=="scan" && kernel=="spk_spectral_epilogue") args[0].buffer=nullptr;
        std::string variant=kernel=="spk_minilab_image" ? "spk_minilab_image_linear_push" :
                                                        std::string(kernel)+"_push";
        if (fault=="variant") variant="spk_unknown";
        /*dispatch*/
        return true;
    }
};
}
struct Image {gpu::BufferRef buf; unsigned w=2,h=1; size_t pixels() const{return w*h;}
              size_t elements() const{return pixels()*3;}};
struct Pipeline {
    gpu::Recorder recorder, *gpu_=&recorder;
    struct Timer { Timer(void*, const char*) {} };
    struct Progress {int fired; bool is_cancelled(){return false;}} *progress_=nullptr;
    static constexpr unsigned kNumWavelengths=81, kNegativeHueLayerSamples=2,
        kNegativeHueGamutHues=2, kNegativeHueGamutLevels=2, kNegativeHueMapSide=2;
    struct {gpu::BufferRef print_curve_x, print_curve_y, print_curve_inv, di_chd,di_zero_base,di_ixs,
        di_curve_x,di_curve_inv,di_curve_y,scan_chd,scan_base,scan_ixs; unsigned print_curve_k=2;} baked_;
    struct {struct {unsigned k=2;} curve;} di_;
    struct {struct {bool scan_film=false;} io;} params_;
    gpu::BufferRef print_chd_,print_base_,print_ixs_,minilab_table_,negative_hue_layers_,
                   negative_hue_gamut_,negative_hue_map_;
    double print_gain_[3]={1,1,1},print_offset_[3]={},print_exposure_gain_[3]={1,1,1};
    float minilab_lo_[3]={},minilab_inv_[3]={};
    unsigned minilab_side_=65;
    const void* path_lut_=minilab_table_.get();
    uint64_t path_payload_=0x18961f7e6acb3522ULL;
    bool minilab_active_, negative_hue_active_, mask_on_=false, dodge_burn_active_=false;
    static bool pointwise_fusion_enabled(){return true;}
    static bool print_grain_wanted(){return false;}
    static double enlarger_blur_sigma(){return 0;}
    static bool minilab_enlarger(float*,std::string&){return true;}
    static bool negative_hue_params(float*,std::string&){return true;}
    static bool node_optical_dodge_burn(...){return false;}
    static bool node_enlarger_linear_blur(...){return false;}
    static bool node_print_grain(...){return false;}
    static bool node_contrast_mask_epilogue(...){return false;}
    static bool alloc_like(const Image&,Image& out,std::string&) {out=Image{};return true;}
    static void fill3(double* v,double x){v[0]=v[1]=v[2]=x;}
    /*barrier*/
    /*nodes*/
    bool execute(bool stock2383,r05path::Probe& observation,Image cur) {
        std::string error;
        minilab_active_=stock2383;
        negative_hue_active_=!stock2383 && fault!="unready";
        dodge_burn_active_=fault=="mask";
        if (fault=="payload") path_payload_^=1;
        struct {struct {double c_filter_neutral=0,m_filter_neutral,y_filter_neutral,
            m_filter_shift=0,y_filter_shift=0,filter_shift_scale=1;} enlarger;} params;
        params.enlarger.m_filter_neutral=stock2383 ? 50.56998940268494 : 60.15255680401095;
        params.enlarger.y_filter_neutral=stock2383 ? 57.61856208793342 : 70.85597546370028;
        if (fault=="shift") params.enlarger.m_filter_shift=1;
        int out;
        observation.target=(fault=="unrefreshed" && observation.seq==2) ? nullptr : &out;
        /*cc*/
        std::vector<double> light(81,1), ixs(243,1);
        /*head*/
        if (fault=="nan") light.back()=NAN;
        if (!observation.spectrum(light,ixs)) return false;
        observation.p.gain=r05path::triple(print_gain_);
        observation.p.offset=r05path::triple(print_offset_);
        observation.p.exposure=r05path::triple(print_exposure_gain_);
        Image next;
        /*route*/
        return true;
    }
};
int main(int argc,char** argv) {
    if (argc!=3) return 3;
    fault=argv[2];
    const bool stock2383=std::string_view(argv[1])=="kodak_2383";
    unsigned session=0;
    r05path::Print saved;
    int kept[2];
    Image source;
    for (int i=0; i<2; ++i) {
        r05path::Probe rp;
        if (i && fault=="session") session=0;
        if (!rp.begin(session,argv[1]) || !rp.seq) return 2;
        const bool hit=i && fault!="fresh" && fault!="swapped" && fault!="unrefreshed" && fault!="replaced";
        if (hit || fault=="cold_hit") {
            if (!rp.reuse(saved,&kept[fault=="stale"])) return 2;
        } else {
            Pipeline pipe;
            rp.p.negative_cached=i || fault=="warm";
            if (i && fault=="swapped") source=Image{};
            if (i && fault=="replaced") saved={};
            if (!rp.bind_negative(source.buf.get(),saved) || !pipe.execute(stock2383,rp,source)) return 2;
            rp.p.origin=rp.seq;
            rp.p.kept=&kept[i];
            saved=rp.p;
        }
        if (!rp.write(fault=="fake_fresh" ? false : hit)) return 2;
    }
}
'''


class ProductPatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blobs = probe.product()
        cls.src = probe.instrument(cls.blobs)

    def test_drift(self):
        for name, data in self.blobs.items():
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "source drift"):
                probe.instrument({**self.blobs, name: data + b" "})
        with self.assertRaises(ValueError):
            probe.install(Path(__file__).resolve().parents[2], verify=True)

    def test_boundaries(self):
        for name, anchors in {
            "pipeline/engine.cpp": ["state.negative = std::move(kept);\n    state.path_print = {};",
                                    "tier.path_print = {};", "rp.begin(session->r05_path_seq",
                                    "rp.bind_negative(negative.buf.get()", "if (!gpu->flush(error))",
                                    "state.path_print = {};", "rp.reuse(state.path_print", "trace.success = process(gpu",
                                    "if (!trace.success)", "rp.write(result.print_cached)", "state.path_print = rp.p"],
            "pipeline/pipeline.cpp": ["gpu_->upload_lut_3d", "path_lut_ = minilab_table_.get()",
                                      "rp->target = &print_constants_", "print_constants(*colour_",
                                      "print_ixs_ = gpu_->upload_persistent_f32", "rp->spectrum(",
                                      "rp->measuring = true", "node_negative_hue(negative", "rp->finish("],
            "core/printing.cpp": ["double cc[3]", "rp->target==&out", "rp->calibrate(cc)", "color_enlarger(light,"],
            "gpu/vulkan_gpu.cpp": ["spk_minilab_image_linear", "variant = push ? push->variant",
                                   "vkCmdDispatch(batch_cb_", "rp->dispatch(kernel, variant, args)"],
        }.items():
            i = 0
            for anchor in anchors:
                i = self.src[name].index(anchor, i) + len(anchor)

    def test_production_nodes(self):
        code = fixture(self.src)
        self.assertEqual(code.count('gpu_->dispatch("spk_print_expose_develop"'), 1)
        self.assertIn("gpu::Arg::buf(negative_hue_map_)", code)
        self.assertIn("if (!gpu_->node_barrier(error))", code)

    def test_guards(self):
        for flag in ("SPK_V2_REFERENCE_OPTICAL", "SPK_NEGATIVE_HUE", "SPEKTRAFILM_DISABLE_FUSION"):
            self.assertIn(f'std::getenv("{flag}")', self.src[probe.EXTRA])
        self.assertIn("rp->paper2383()", self.src["pipeline/pipeline.cpp"])
        self.assertIn("!rp || rp->arm!='S'", self.src["pipeline/pipeline.cpp"])


def replay(root, *, setup=None):
    """Compile only the synthetic recorder. Keep the isolated evidence for review."""
    if (not root.is_absolute() or ".." in root.parts or root.anchor.startswith(("\\\\", "//"))
            or any(probe.is_link(p.lstat()) or os.path.lexists(p / ".git") for p in root.parents)):
        raise ValueError("expected a new local directory outside Git")
    root.mkdir()
    code = fixture(probe.instrument(probe.product()))
    if setup is not None:
        code = probe.once(code, "/*head*/", setup)
    (root / "replay.cpp").write_text(code, encoding="utf-8")
    env = {**os.environ, "TEMP": str(root), "TMP": str(root), "TMPDIR": str(root)}
    exe = root / ("replay.exe" if os.name == "nt" else "replay")
    subprocess.run(["g++", "-std=c++20", "-DSPK_VULKAN_BACKEND", "replay.cpp", "-o", str(exe)],
                   cwd=root, env=env, timeout=60, check=True)
    for name in ("SPK_V2_REFERENCE_OPTICAL", "SPK_NEGATIVE_HUE", "SPEKTRAFILM_DISABLE_FUSION", "R05_ARM"):
        env.pop(name, None)

    def run(arm, fault, expected=0, **flags):
        path = root / f"{arm}-{fault}.jsonl"
        paper = "kodak_2383" if arm in "AFS" else "kodak_2393"
        if fault == "paper":
            paper = "kodak_2393"
        result = subprocess.run([str(exe), paper, fault], cwd=root, timeout=10,
                                env={**env, "R05_PATH_ARM": arm, "R05_PATH_RECEIPT": str(path), **flags})
        rows = [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []
        late = fault in ("stale", "session", "fake_fresh", "swapped", "unrefreshed", "replaced")
        if result.returncode != expected or len(rows) != (2 if not expected else int(late)):
            raise ValueError(f"unexpected outcome for {arm} {fault}")
        return rows

    table = "spk_minilab_image,spk_spectral_epilogue"
    fused = "spk_print_expose_develop,spk_spectral_epilogue"
    split = "spk_spectral_epilogue,spk_print_exposure,spk_curves,spk_spectral_epilogue"
    arms = dict(A=table, F=fused, S=split, D=fused, E=fused, H=fused+",spk_negative_hue")
    ref = [struct.pack(">d", v).hex() for v in (0, 50.56998940268494, 57.61856208793342)]
    other = [struct.pack(">d", v).hex() for v in (0, 60.15255680401095, 70.85597546370028)]
    for arm, kernels in arms.items():
        first, second = run(arm, "hit")
        variants = ",".join(k.replace("minilab_image", "minilab_image_linear") + "_push" for k in kernels.split(","))
        if (first["kernels"] != kernels or first["variants"] != variants or first["hue"] != int(arm=="H")
                or first["hue_ready"] != int(arm in "DEH")
                or first["route"] != {"A":"table", "S":"split"}.get(arm, "fused")
                or first["native_cc"] != (ref if arm in "AFS" else other)
                or first["cc"] != (ref if arm in "AFSD" else other)
                or first["table"] != ("18961f7e6acb3522" if arm=="A" else "")
                or first["cached"] != 0 or first["seq"] != first["origin"] or first["seq"] != 1
                or second != {**first, "seq": 2, "cached": 1}):
            raise ValueError(f"wrong receipt for {arm}")
    if run("A", "ssbo")[0]["variants"] != "spk_minilab_push,spk_spectral_epilogue_push":
        raise ValueError("wrong table shader")
    a, b = run("E", "fresh")
    if b != {**a, "seq": 2, "origin": 2, "negative_cached": 1}:
        raise ValueError("new print incorrectly inherited the first")
    faults = dict(A="payload lut mask paper cold_hit stale session fake_fresh warm",
                  F="ixs barrier scan variant", S="curve", D="shift nan swapped unrefreshed replaced",
                  H="unready skipped hue")
    for arm, cases in faults.items():
        for case in cases.split():
            run(arm, case, 2)
    run("A", "reference", 2, SPK_V2_REFERENCE_OPTICAL="0")
    run("F", "fusion", 2, SPEKTRAFILM_DISABLE_FUSION="1")
    run("H", "force", 2, SPK_NEGATIVE_HUE="force")
    # Frozen Vulkan KernelSpec counts. Deliberately independent of the probe's
    # slot declarations. Both spectral calls in S must be exercised.
    widths = dict(A=(13, 7), F=(10, 7), S=(7, 4, 6, 7), D=(10, 7), E=(10, 7), H=(10, 7, 8))
    for arm, nodes in widths.items():
        for call, count in enumerate(nodes):
            for slot in range(count):
                run(arm, f"swap-{call}-{slot}", 2)
    print("CPU recorder only: 8 valid pairs, 25 control faults and 120 slot swaps rejected")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--cpu":
        replay(Path(sys.argv[2]))
    else:
        unittest.main()
