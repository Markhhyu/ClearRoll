"""Extract the dual-radius lifetime sequence verbatim except observer calls."""
from pathlib import Path
import sys


def between(text, start, end):
    if text.count(start) != 1:
        raise ValueError(start)
    i = text.index(start)
    return text[i:text.index(end, i)]


def source(engine):
    core = (engine / "core/params.hpp").read_text(encoding="utf8")
    pipeline = (engine / "pipeline/pipeline.cpp").read_text(encoding="utf8")
    params = between(core, "struct DirCouplersParams {", "\n};") + "\n};"
    components = between(pipeline, "std::vector<Blur::Component> Pipeline::dir_coupler_diffusion_same()",
                         "Blur::Demand Pipeline::film_couplers_demand()")
    body = between(pipeline, "const std::vector<Blur::Component> diff_same = dir_coupler_diffusion_same();",
                   "\n    };")
    if body.count("blur_.mixture(raw_same_") != 2 or body.count("blur_.mixture(raw_inter_") != 2:
        raise ValueError("sites")
    return (params + "\nstruct Components {\n"
            "    struct { struct { DirCouplersParams dir_couplers; } film_render; } params_;\n"
            "    double pixel_size_um_;\n" + components.replace("Pipeline::", "") +
            "    bool run(gpu::Recorder* gpu_, Image& d_in, Image& d_out, std::string& error) {\n"
            '#include "dual26.hpp"\n'
            "        auto sequence = [&]() -> bool {\n        " +
            body.replace("blur_.mixture(raw_", "observe(raw_") +
            "\n        };\n        return sequence() && seen == 4 && gpu_->live == 3 && verify_peaks();\n    }\n};\n")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[4] / "engine/src"
    with Path(sys.argv[1]).open("x", encoding="utf8") as stream:
        stream.write(source(root))
