"""RAM and commit admission in addition to raw01_monitor's device checks."""

import ctypes


def available_mib():
    status = ctypes.create_string_buffer(64)  # Windows MEMORYSTATUSEX
    ctypes.c_uint32.from_buffer(status).value = len(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(status):
        raise OSError("system memory")
    return tuple(ctypes.c_uint64.from_buffer(status, offset).value // 2**20 for offset in (16, 32))


def with_memory(watch, read=available_mib):
    class MemoryWatch(watch):
        def _record(self, stage, flags, **fields):
            try:
                physical, commit = read()
                if any(type(v) is not int or v < 0 for v in (physical, commit)):
                    raise ValueError
                fields.update(physical_mib=physical, commit_mib=commit)
                floor = (16 if stage == "idle" else 6) * 1024
                if physical <= floor:
                    flags.append("sys_mem_breach")
                if commit <= floor:
                    flags.append("commit_breach")
            except (OSError, ValueError, TypeError, AttributeError):
                flags.append("sys_mem_missing")
            if flags:
                fields["complete"] = False
            return super()._record(stage, flags, **fields)

    return MemoryWatch
