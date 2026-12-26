"""Process creation timing for an already started deployment. No image."""
from contextlib import contextmanager
import subprocess
from pathlib import Path
from time import perf_counter_ns, thread_time_ns
from unittest.mock import patch


@contextmanager
def creation(result):
    launch = subprocess.Popen

    def timed(*args, **kwargs):
        if not args or not isinstance(args[0], (tuple, list)) or Path(args[0][0]).name != "clearroll-host.exe":
            return launch(*args, **kwargs)
        begin, cpu = perf_counter_ns(), thread_time_ns()
        child = launch(*args, **kwargs)
        try:
            result.append([perf_counter_ns()-begin, thread_time_ns()-cpu])
        except BaseException:
            with child:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)
            raise
        return child

    with patch.object(subprocess, "Popen", timed):
        yield
