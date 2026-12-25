"""Instrument only the exported copy. Keep the unmodified host for controls."""

import importlib.util
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "src"


def _base():
    path = Path(__file__).resolve().parents[1] / "raw01c_probe/instrument.py"
    spec = importlib.util.spec_from_file_location("raw01c_base", path)
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    return base


# PV2 retains CAM16, its lightness shoulder and the same matrix in both arms.
# Only the d > threshold chroma knee is disabled. A separate PV1 diagnostic
# can retain the round trip with the knee disabled, too.
KNEE = r"""
                const auto control=std::getenv("RAW01D_ARM");
                if(control && (!std::strcmp(control,"neutral") ||
                    (working_linear && !std::strcmp(control,"off")))){
                    if(k.size()!=22 || req.proof_long_edge || req.no_film) return false;
                    k[12]=std::numeric_limits<float>::max();
                }
                knee_enabled=k[12]!=std::numeric_limits<float>::max();
"""


def instrument(engine, view, shader):
    base = _base()
    once = base.once
    for anchor in ("float threshold = constants.value[12]", "if (d > threshold) {",
                   "if (Ln > lc_threshold) {"):
        if shader.count(anchor) != 1:
            raise ValueError("unexpected shader")
    engine, view = base.instrument(engine, view)
    engine = engine.replace("RAW01C_", "RAW01D_")
    view = view.replace("RAW01C_", "RAW01D_")
    engine = once(engine, "working_linear || !request.no_film || request.proof_long_edge",
                  "request.no_film || request.proof_long_edge || !request.rgba16")
    engine = once(engine, '&& std::strcmp(arm, "on")', '&& std::strcmp(arm, "on") && std::strcmp(arm, "neutral")')
    engine = once(engine, 'delivery = !std::strcmp(arm, "on");',
                  'delivery = working_linear || std::strcmp(arm, "off");')
    view = once(view, 'req.target_space != "sRGB" || !req.no_film',
                'req.target_space != "sRGB" || req.no_film || !req.rgba16 || req.linear_output')
    view = once(view, "use_shoulder=false;", "use_shoulder=false, knee_enabled=false;")
    anchor = '                auto cb=gpu->upload(cmax,size_t(cmax_count)*4,error);'
    view = once(view, anchor, KNEE + anchor)
    view = once(view, r'%d %d %u %u\n",', r'%d %d %u %u %d %d %d\n",')
    view = once(view, "int(use_shoulder),w,h);",
                'int(use_shoulder),w,h,int(knee_enabled),int(req.rgba16),int(req.target_space=="sRGB"));')
    return engine, "#include <limits>\n" + view
