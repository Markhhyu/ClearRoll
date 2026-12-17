"""Exercise native C++ RPC slot reservation, descriptor and stdout fallback."""
import json
import mmap
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import uuid

MIB = 1 << 20
SLOT = (144 if os.name == "nt" else 40) * MIB
TOTAL = 64 + 3 * SLOT


def exercise(writer, ring, env):
    for n, busy in [(65535, False), (65536, False), (SLOT, False),
                    (SLOT + 1, False), (3840 * 2560 * 8, False),
                    (2560 * 1707 * 8, False), (262144, True)]:
        states = [3 if busy else 0] * 3
        struct.pack_into("<7I", ring, 0, 0x53504B53, 1, 3, SLOT, *states)
        buf = subprocess.check_output([writer, str(n)], env=env, timeout=45)
        size, length = struct.unpack_from("<II", buf)
        h = json.loads(buf[8:8 + size])
        expected = 65536 <= n <= SLOT and not busy
        if expected:
            index = h["_shm"]["slot"]
            assert 0 <= index < 3 and h["_shm"]["len"] == n and length == 0
            states[index] = 1
            start = 64 + index * SLOT
            pixels = ring[start:start+n]
        else:
            assert "_shm" not in h and length == n
            pixels = memoryview(buf)[8 + size:]
        assert h["direct"] is expected and len(buf) == 8 + size + length
        assert struct.unpack_from("<3I", ring, 16) == tuple(states)
        assert pixels == b"\xa5" * n
        print(n, "busy" if busy else "free", "sink" if expected else "pipe")


def main(writer):
    if not __debug__:
        raise RuntimeError("assertions required")
    if os.name == "nt":
        name = "Local\\frames-" + uuid.uuid4().hex
        with mmap.mmap(-1, TOTAL, tagname=name) as ring:
            exercise(writer, ring, dict(os.environ, CLEARROLL_SHM_NAME=name))
    else:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ring"
            with path.open("x+b") as f:
                f.truncate(TOTAL)
                with mmap.mmap(f.fileno(), TOTAL) as ring:
                    exercise(writer, ring, dict(os.environ, CLEARROLL_SHM_PATH=str(path)))


if __name__ == "__main__":
    main(sys.argv[1])
