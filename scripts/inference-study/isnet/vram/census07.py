"""Local measurement helper only. No compilation or library discovery here."""
import ctypes as ct
import hashlib
from pathlib import Path


def bind(path, expected):
    dll = Path(path).resolve(strict=True)
    if dll.name != "census07.dll" or hashlib.sha256(dll.read_bytes()).digest() != expected:
        raise ValueError("census lock")
    census = ct.CDLL(str(dll)).census
    if ct.sizeof(ct.c_ulong) != 4:
        raise RuntimeError("platform")
    census.argtypes = [ct.POINTER(ct.c_ulong), ct.c_ulong]
    census.restype = ct.c_int

    def exclusive(*allowed):
        if len(allowed) > 1 or any(type(pid) is not int or not 0 < pid <= 0xffffffff for pid in allowed):
            raise ValueError("pid count")
        value = census((ct.c_ulong * len(allowed))(*allowed), len(allowed))
        if value:
            raise RuntimeError("external-load" if value == 1 else "census")

    return exclusive
