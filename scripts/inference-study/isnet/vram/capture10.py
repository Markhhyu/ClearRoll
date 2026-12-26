"""DIR-10 isolated host additions; keep the original sampler and release checks."""
from unittest.mock import patch
from ladder import check
from replay10 import MODES


def unobserved(name, context, guard, image, dims, tag, basic, native, started):
    import capture09
    import dir_capture
    legacy = dir_capture.one

    def select(ctx, g, fixture, size, arm, execution, timing):
        check(execution == "default" and not timing and tag == arm and arm in ("D", "C"), "variant")
        return legacy(ctx, g, fixture, size, arm, MODES[name], False)

    with patch.object(dir_capture, "one", select):
        return capture09.one(context, guard, image, dims, tag, "plain", basic, native, started)
