"""Generate research overlays only. Apply to a disposable archive, never to a checkout."""

import argparse
import tempfile
from pathlib import Path

import gpu_nodes
from raw_overlay import lf_sha256
from raw_pairs import check

ROOT = gpu_nodes.ROOT
HERE = Path(__file__).resolve().parent
PIPE = gpu_nodes.PIPELINE / "pipeline.cpp"
BASE = "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00"
GPU = Path("engine/src/gpu/vulkan_gpu.cpp")
BIND = Path("engine/cmake/VulkanPushBindings.cmake")
BUILD = Path("engine/CMakeLists.txt")
SHADER = Path("engine/src/shaders/vulkan/spk_dir_eff.comp")


def once(text, anchor, replacement):
    check(text.count(anchor) == 1, "source drift")
    return text.replace(anchor, replacement)


def scoped(text):
    # Tag at recording, including the individual spatial calls inside each Picard step.
    text = gpu_nodes.after(
        text,
        '    Timer t(this, "filming.develop.dir_couplers");',
        '    cr_study::Scope dir_scope("film__single");',
    )
    text = gpu_nodes.after(
        text,
        "        // with DC-invariant 2-step spatial Picard fixed-point iteration.",
        '        cr_study::Scope dual_scope("film__dual");',
    )
    for radius in ("same", "inter"):
        for step in (0, 1):
            name = f"{radius}_{step}"
            anchor = f"            if (!blur_.mixture(raw_{name},"
            text = once(text, anchor, f'            cr_study::Scope blur_scope("film__{name}");\n' + anchor)
    return '#include "../gpu/gpu_stage.hpp"\n' + text


# Separate build exclusively for the synthetic chart. No taps in either timing arm.
TAP = r"""
    auto tap = [&](const Image& image) -> bool {
        if (!std::getenv("CR_DIR_SYNTHETIC")) return false;
        if (image.w != 1536 || image.h != 512 || image.c != 3) return true;
        std::vector<float> data(image.elements());
        if (!gpu_->flush(error) || !gpu_->read(image.buf.get(), 0, data.data(), image.bytes(), error))
            return false;
        auto* f = std::fopen("chart.f32", "ab");
        if (!f) return false;
        const auto written = std::fwrite(data.data(), sizeof(float), data.size(), f);
        return std::fclose(f) == 0 && written == data.size();
    };
"""


def tapped(text):
    text = gpu_nodes.after(text, '    Timer t(this, "filming.develop.dir_couplers");', TAP)
    for anchor, expr in [
        ("        // Step 2: iterate only the spatial residual ", "tap(d_in) && tap(d1) && tap(d1_flat)"),
        ("        Image raw_same_1, raw_inter_1,", "tap(d_eff)"),
        ("    if (!eval_step(cmy, out)) return false;", None),
    ]:
        if expr:
            text = once(text, anchor, "        if (!(" + expr + ")) return false;\n" + anchor)
        else:
            text = gpu_nodes.after(text, anchor, "    if (!tap(out)) return false;")
    return "#include <cstdio>\n#include <cstdlib>\n" + text


def generate(out, candidate, mode):
    check(not any(p.is_symlink() or p.is_junction() for p in (out, *out.absolute().parents)), "redirected")
    out = out.resolve()
    check(not out.exists() and not out.is_relative_to(ROOT), "need fresh external output")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "overlay"
        assemble(stage, candidate, mode)
        check(not out.exists() and not out.is_symlink(), "output occupied")
        stage.rename(out)


def assemble(out, candidate, mode):
    pins = {
        BUILD: "ac8dd2cb912394b9f137400b0710143c60418953a30cfd4fb2bd29a6ebcc6285",
        BIND: "6e9bac856bc422b595947b468cbee9d78a4cd00cddc414581f21168ced4a7789",
        GPU: "9da57377f61d987f6effee4c39ee1e5fccd746485aa1b99d005640ea790ffecd",
        PIPE: BASE,
        **{gpu_nodes.PIPELINE / k: v for k, v in gpu_nodes.PINS.items()},
    }
    files = {path: (ROOT / path).read_text("utf8") for path in pins}
    check(all(lf_sha256(files[k]) == v for k, v in pins.items()), "source drift")
    if mode == "trace":
        files.update(gpu_nodes.sources())
    if candidate:
        import dir_candidate

        (out / PIPE.parent).mkdir(parents=True)
        (out / PIPE).write_text(files[PIPE], "utf8", newline="\n")
        dir_candidate.apply(out)
        files[PIPE] = (out / PIPE).read_text("utf8")
        files[BUILD] = once(
            files[BUILD], "spk_lincomb3 spk_log10_guarded", "spk_lincomb3 spk_dir_eff spk_log10_guarded"
        )
        files[BIND] = gpu_nodes.after(
            files[BIND], "set(SPK_PUSH_spk_lincomb3 4:1)", "set(SPK_PUSH_spk_dir_eff 3:1)"
        )
        files[GPU] = gpu_nodes.after(
            files[GPU], '    {"spk_lincomb3", 6, kWorkgroup},', '    {"spk_dir_eff", 5, kWorkgroup},'
        )
        files[SHADER] = (HERE / "dir_candidate.comp").read_text("utf8")
        check(
            lf_sha256(files[SHADER]) == "0a0247d00d37ed9d2248ca59bd384ec0a503c9d4468a0dac39056d93c30f9e63",
            "shader drift",
        )
    if mode == "trace":
        files[PIPE] = scoped(files[PIPE])
    elif mode == "chart":
        files[PIPE] = tapped(files[PIPE])
    else:
        check(mode == "plain", "invalid mode")
    for path, data in files.items():
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        (out / path).write_text(data, encoding="utf8", newline="\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("mode", choices=("plain", "trace", "chart"))
    cli.add_argument("--candidate", action="store_true")
    args = cli.parse_args()
    generate(args.output, args.candidate, args.mode)
