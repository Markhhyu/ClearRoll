"""Only the already qualified ISNet timing deployment, never an FP16 model."""
from contextlib import contextmanager
import os
from pathlib import Path
from unittest.mock import patch

import capture13
import probe13
from ladder import check

LEVEL = "CLEARROLL_ORT_OPT_LEVEL"


@contextmanager
def requested(role, result):
    import dir_capture as dc
    tm = dc.pc.tm
    host = dc.pc.m.host
    model = dc.pc.m.trial.MODEL
    check(role in ("A", "B") and LEVEL not in os.environ
          and model.name == "isnet-general-use.onnx", "request")
    original = host.subprocess.Popen

    def spawn(*args, **kwargs):
        if args and isinstance(args[0], (list, tuple)) and Path(args[0][0]).name == "clearroll-host.exe":
            env = kwargs["env"]
            check(Path(env["CLEARROLL_SEGMENTATION_MODEL"]) == model and LEVEL not in env
                  and env[probe13.FLAG] == "1" and env[dc.SYNC] == "1"
                  and "CLEARROLL_RETOUCH_CACHE_DIR" not in env and "level" not in result, "launch")
            if role == "A":
                env[LEVEL] = "disable"
            result["level"] = env.get(LEVEL)
        return original(*args, **kwargs)

    with capture13.instrument(True, result), patch.object(host.subprocess, "Popen", spawn):
        yield

def verify_order(levels):
    check(levels == ["disable" if r == "A" else None for r in "ABBABAAB"], "order")
