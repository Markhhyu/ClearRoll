"""Exercise native C++ RPC slot reservation, descriptor and stdout fallback."""
import json
import mmap
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import uuid

from pairs import stats

MIB = 1 << 20
SLOT = (144 if os.name == "nt" else 40) * MIB
TOTAL = 64 + 3 * SLOT
PATTERN = bytes(((i * 37) ^ (i >> 8)) & 255 for i in range(65536))


def truth(n):
    return PATTERN * (n // 65536) + PATTERN[:n % 65536]


def exercise(writer, ring, env):
    for n, busy in [(65535, False), (65536, False), (SLOT, False),
                    (SLOT + 1, False), (3840 * 2560 * 8, False),
                    (2560 * 1707 * 8, False), (262144, 2), (262144, 3)]:
        states = [3] * busy + [0] * (3 - busy)
        struct.pack_into("<7I", ring, 0, 0x53504B53, 1, 3, SLOT, *states)
        buf = subprocess.run([writer, str(n)], env=env, timeout=45, check=True, capture_output=True).stdout
        size, length = struct.unpack_from("<II", buf)
        h = json.loads(buf[8:8 + size])
        expected = 65536 <= n <= SLOT and busy < 3
        if expected:
            index = h["_shm"]["slot"]
            assert busy <= index < 3 and h["_shm"]["len"] == n and length == 0
            states[index] = 1
            start = 64 + index * SLOT
            pixels = ring[start:start+n]
        else:
            assert "_shm" not in h and length == n
            pixels = memoryview(buf)[8 + size:]
        assert h["direct"] is expected and len(buf) == 8 + size + length
        assert struct.unpack_from("<3I", ring, 16) == tuple(states)
        assert pixels == truth(n)
        print(n, int(busy), "occupied", "sink" if expected else "pipe")
    if "--timing" in sys.argv:
        measure(writer, ring, env)


def measure(writer, ring, env):
    # Warm mapping. Include process launch and receive through materialization
    # in wall time. Only the writer segment excludes process startup.
    n = 2560 * 1707 * 8
    expected = truth(n)
    samples = [[], []]
    for order in range(8):
        for busy in (order % 2, 1 - order % 2):
            states = [3 if busy else 0] * 3
            struct.pack_into("<3I", ring, 16, *states)
            start = time.perf_counter_ns()
            result = subprocess.run([writer, str(n)], env=env, timeout=45, check=True, capture_output=True)
            buf = result.stdout
            size, length = struct.unpack_from("<II", buf)
            h = json.loads(buf[8:8 + size])
            if busy:
                assert "_shm" not in h and length == n
                pixels = buf[8 + size:]
            else:
                slot = h["_shm"]["slot"]
                assert 0 <= slot < 3 and h["_shm"]["len"] == n and length == 0
                states[slot] = 1
                offset = 64 + slot * SLOT
                pixels = ring[offset:offset + n]
            wall = time.perf_counter_ns() - start
            assert pixels == expected and h["direct"] == (not busy)
            assert tuple(states) == struct.unpack_from("<3I", ring, 16)
            samples[busy].append((int(result.stderr)/1e6, wall/1e6))
            del pixels, result, buf
    for k, name in enumerate(("writer", "wall")):
        free, busy = [[s[k] for s in arm] for arm in samples]
        print(name, free, busy)
        print("free, busy, paired delta", stats(free), stats(busy), stats([b-a for a,b in zip(free,busy)]))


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
