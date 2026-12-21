"""Permit only the current isolated synthetic child in the sampler."""
import ctypes as ct
from pathlib import Path
from unittest.mock import patch

from capture08 import CheckedQuery, checked_close, require


def pid_from_handle(process):
    getter = ct.WinDLL("kernel32", use_last_error=True).GetProcessId
    getter.argtypes = [ct.c_void_p]
    getter.restype = ct.c_ulong
    return getter(process._handle)


class Owner:
    def __init__(self, basic, original, executable, identify=pid_from_handle):
        self.basic, self.original = basic, original
        self.executable = executable
        self.identify = identify
        self.child = None
        self.count = 0

    def verify(self, pid):
        proc = self.child
        require(proc is not None and type(pid) is int and 0 < pid <= 0xffffffff
                and pid == proc.pid and proc.poll() is None
                and self.executable == Path(proc.args[0])
                and self.identify(proc) == pid, "ownership")

    def guard(self, *allowed):
        if not allowed:
            self.original()
            self.basic.plain()
            return
        require(len(allowed) == 1, "ownership")
        pid = allowed[0]
        self.verify(pid)
        self.basic.validate(self.basic.probe(pid, None))
        self.verify(pid)
        self.count += 1


def one(context, guard, image, dims, variant, basic, native, on_launch):
    import capture07
    pc = capture07.pc
    tm = pc.tm
    host = pc.m.host.Host
    original = host.__init__
    monitor = context[-1]
    owner = Owner(basic, tm.exclusive, context[0]/"engine/host/clearroll-host.exe")
    query = monitor.query
    require(not query.error and not query.prime_error and not query.errors
            and tuple(query.counters) == tuple(tm.GPU) == ("local", "shared"), "initialization")

    def started(h, *args, **kwargs):
        require(owner.child is None, "ownership")
        original(h, *args, **kwargs)
        owner.child = h.proc
        on_launch()

    with (checked_close(tm.launch.k), patch.object(host, "__init__", started),
          patch.object(monitor, "query", CheckedQuery(query)),
          patch.object(tm, "exclusive", owner.guard)):
        native()
        result = capture07.one(context, guard, image, dims, variant, duplicate=True)
        native()
        owner.guard()
        require(owner.child is not None and owner.child.poll() == 0, "shutdown")
    diag = guard.diagnostic
    ticks = sum((r["samples"] or 0)+sum((r["invalid"] or {}).values())
                for r in diag["segments"].values())
    # Construction calls Samples.free once, then every tick plus extra checks.
    require(ticks > 0 and ticks+2 <= owner.count <= 2*ticks+1, "coverage")
    return result, [ticks, owner.count]
