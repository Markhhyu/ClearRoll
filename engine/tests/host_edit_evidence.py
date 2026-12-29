"""Structured evidence for the three native edit regressions, from the hosts used in each test."""
import json
from pathlib import Path

from host_proof import good


class EditEvidence:
    def __init__(self):
        self.source = None
        self.running = None

    def observe(self, host):
        if self.running is not None:
            raise RuntimeError("previous edit host did not shut down")
        self.running = host
        hello, _ = good(host, "hello")
        backend = hello["backend"]["render_core"]
        if backend != "native-vulkan" or not __debug__:
            raise RuntimeError("edit checks require native Vulkan and enabled assertions")
        exe, flag, resources = host.p.args
        current = dict(host=str(Path(exe).resolve()), resources=str(Path(resources).resolve()), backend=backend)
        if flag != "--resources" or (self.source is not None and current != self.source):
            raise RuntimeError("edit checks must use the same host and resources throughout")
        self.source = current

    def shutdown(self, host):
        try:
            if host is not self.running or host.p.poll() is not None:
                raise RuntimeError("edit host exited before shutdown")
            good(host, "shutdown")
            code = host.p.wait(timeout=20)
            if code != 0:
                raise RuntimeError(f"edit host failed during shutdown ({code})")
            self.running = None
        finally:
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=20)

    def report(self, cases):
        if self.running is not None or not self.source or not cases:
            raise RuntimeError("no native edit evidence")
        print("CLEARROLL_EDIT " + json.dumps(dict(**self.source, cases=cases)), flush=True)
