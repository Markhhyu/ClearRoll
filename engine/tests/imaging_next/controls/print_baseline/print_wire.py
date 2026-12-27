"""Serial RPC only. One cold process at a time, bounded by the batch wall clock."""

import math
import re
import struct
import subprocess
import threading
import time

from print_checks import WARM, canonical, decode, equal, old, require


LIMIT = 110
FAILURE = re.compile(
    r"VK_ERROR|device[\s_-]+(?:is[\s_-]+)?lost\b|"
    r"out[\s_-]+of[\s_-]+(?:(?:device|host)[\s_-]+)?memory\b|"
    r"VkResult[\s:=()'\"\\]*[-−]\s*[1-9][0-9]*\b|clearroll-host\s+(?:error|fatal)\s*:",
    re.I,
)
FLAGS = dict(SPEKTRAFILM_NODE_TIMINGS="1", SPEKTRAFILM_VULKAN_API="1.2",
             SPEKTRALAB_LOCAL_THREADS="1", OMP_NUM_THREADS="1")


def remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("batch deadline")
    return left


def isolate(directory):
    directory.mkdir()
    env = old.isolated(directory)
    env.update(FLAGS)
    return env


def check_errors(value):
    if isinstance(value, dict):
        for key, v in value.items():
            require(not FAILURE.search(key), "device key")
            if key.casefold() == "vkresult":
                require(not (type(v) in (int, float) and v < 0)
                        and not re.match(r"[-−]\s*[1-9]", str(v).strip()), "device result")
            check_errors(v)
    elif isinstance(value, list):
        for item in value:
            check_errors(item)
    elif isinstance(value, str):
        require(not FAILURE.search(value), "device failure")


DISPATCH = b"vulkan dispatch: batched"
FILM_STAGES = ("film_scale_and_expose", "film_boost", "film_overscan", "film_blurs",
               "film_log_and_curves", "film_couplers", "film_grain")


def expected_stderr(warm):
    """Ordered JSON labels after the one Vulkan line for one isolated process."""
    film = [("film_stage", "prefix"),
            *(("film_segment_stage", name) for name in FILM_STAGES),
            ("film_stage", "segment")]
    # session_handlers.cpp joins the decode-time warm-up before opening the session.
    # These nine labels are not evidence of a frame, a warm-up print or a flush.
    labels = film.copy()
    for n, status in enumerate(WARM if warm else ("000",)):
        labels.append(("view_stage", "tier_image"))
        if n == 0:
            # negative_for calls ensure_meter once even with auto exposure disabled.
            labels.extend(("meter_stage", k) for k in ("frames", "sample", "evs_from", "legacy"))
            labels.append(("negative_stage", "meter"))
            labels.extend(film)
            labels.extend(("negative_stage", k) for k in ("film", "flush", "promote_begin"))
        if status[2] == "0":
            labels.extend(("view_stage", k) for k in ("negative", "print_run", "print_pack"))
        labels.append(("view_stage", "print_total"))
    return labels


TIMING_LABELS = frozenset(expected_stderr(True))


def timing_row(line):
    require(len(line) <= 65536, "oversized diagnostic")
    text = line.decode("utf8", "strict")
    check_errors(text)
    raw = line.strip()
    if not raw.startswith((b"{", b"[", b'"')):
        # Also decode an embedded JSON diagnostic for the generic fault check.
        start = re.search(rb"[\[{]", raw)
        if start is None:
            return None
        check_errors(decode(raw[start.start():]))
        return None
    data = decode(raw)
    check_errors(data)
    if not isinstance(data, dict) or "ms" not in data:
        return None
    ms = data.pop("ms")
    require(len(data) == 1 and type(ms) in (int, float) and 0 <= ms < math.inf, "timing value")
    label = next(iter(data.items()))
    require(type(label[1]) is str and label in TIMING_LABELS, "unexpected timing stage")
    return label


def stderr_error(line, *, timed=True):
    """Strict by default for both capture and replay. An empty split tail is not a line."""
    if not line:
        return False
    try:
        label = timing_row(line)
        return timed and label is None and line.rstrip(b"\r\n") != DISPATCH
    except (ValueError, RecursionError):
        return True


def verify_stderr(raw, warm):
    """Verify one entire trace. The caller supplies the process role, never a time limit."""
    lines = raw.split(b"\n")
    require(lines[-1] == b"" and lines[0].removesuffix(b"\r") == DISPATCH, "Vulkan dispatch")
    labels = [timing_row(line) for line in lines[1:-1]]
    require(labels == expected_stderr(warm), "missing, unexpected or reordered timing stage")
    return len(lines) - 1


def read_frame(stream, rid):
    prefix = stream.read(8)
    require(len(prefix) == 8, "short header")
    n, size = struct.unpack("<II", prefix)
    require(0 < n <= 4 << 20 and size <= 1 << 20, "RPC size")
    raw = stream.read(n)
    require(len(raw) == n, "incomplete header")
    header = decode(raw)
    check_errors(header)
    require(set(header) == {"id", "ok", "result"} and header["ok"] is True, "unexpected reply")
    equal(header["id"], rid, "out-of-order RPC")
    payload = stream.read(size)
    require(len(payload) == size, "short payload")
    return header["result"], payload


def receipt(proc, lines, errors, size, drained, tail, count):
    return dict(pid=proc.pid, code=proc.returncode, stderr_lines=lines, stderr_errors=errors,
                stderr_bytes=size, stderr_drained=drained, stdout_drained=not tail, calls=count)


def check_exit(record, count):
    for key in ("pid", "stderr_lines", "stderr_bytes"):
        require(type(record[key]) is int and record[key] >= 0, key)
    require(record["pid"] and record["stderr_lines"] <= record["stderr_bytes"] <= 4 << 20,
            "host stderr size")
    equal(record, dict(pid=record["pid"], code=0, stderr_lines=record["stderr_lines"],
                       stderr_errors=0, stderr_bytes=record["stderr_bytes"], stderr_drained=True,
                       stdout_drained=True, calls=count), "host termination")


class Host:
    def __init__(self, cmd, directory, deadline):
        self.deadline = deadline
        self.directory = directory
        self.count = self.lines = self.errors = self.size = 0
        self.drained = False
        self.tail = True
        self.expired = False
        self.command = cmd

    def __enter__(self):
        root = self.directory / "isolated"
        env = isolate(root)
        remaining(self.deadline)
        self.p = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env, cwd=root)
        self.worker = threading.Thread(target=self.drain, daemon=True)
        self.timer = threading.Timer(max(0, self.deadline - time.monotonic()), self.timeout)
        self.timer.start()
        self.worker.start()
        return self

    def timeout(self):
        self.expired = True
        self.p.kill()

    def drain(self):
        with (self.directory / "stderr.txt").open("xb") as out:
            for line in iter(lambda: self.p.stderr.readline(65537), b""):
                self.size += len(line)
                self.lines += 1
                if len(line) > 65536 or self.size > 4 << 20:
                    self.errors += 1
                    self.p.kill()
                    continue
                out.write(line)
                if stderr_error(line):
                    self.errors += 1
            self.drained = True

    def call(self, method, params=None, *, pixels=False):
        remaining(self.deadline)
        require(self.errors == 0, "stderr failure")
        self.count += 1
        request = canonical(dict(id=self.count, method=method, params=params or {})).encode()
        self.p.stdin.write(struct.pack("<II", len(request), 0) + request)
        self.p.stdin.flush()
        reply, payload = read_frame(self.p.stdout, self.count)
        require(bool(payload) == pixels, f"{method}: unexpected payload")
        return (reply, payload) if pixels else reply

    def _cleanup(self, primary):
        # A killed child cannot pass normal shutdown checks. Still drain and
        # record its actual status, even on a failed marker or broken pipe.
        errors = []

        def attempt(fn, *args):
            try:
                return fn(*args)
            except BaseException as error:
                errors.append(error)

        if attempt(self.p.poll) is None:
            attempt(self.p.kill)
            attempt(self.p.wait, 2)
        attempt(self.timer.cancel)
        attempt(self.timer.join, 1)
        attempt(self.worker.join, 2)
        for pipe in (self.p.stdin, self.p.stdout, self.p.stderr):
            attempt(pipe.close)
        self.exit_record = receipt(self.p, self.lines, self.errors, self.size, self.drained,
                                   self.tail, self.count)
        attempt(old.save, self.directory / "exit.json", self.exit_record)
        if errors:
            first = primary if primary is not None else errors.pop(0)
            for other in errors:
                first.add_note(f"host cleanup: {other!r}")
            if primary is None:
                raise first

    def __exit__(self, exc_type, exc, tb):
        if exc is not None:
            self._cleanup(exc)
            return False
        try:
            equal(self.call("shutdown"), {}, "shutdown")
            self.p.stdin.close()
            self.tail = bool(self.p.stdout.read(1))
            require(not self.tail, "unconsumed stdout")
            self.p.wait(timeout=remaining(self.deadline))
        except BaseException as first:
            self._cleanup(first)
            raise
        self._cleanup(None)
        require(not self.expired and not self.worker.is_alive(), "host timeout or stderr stalled")
        check_exit(self.exit_record, self.count)
        verify_stderr((self.directory / "stderr.txt").read_bytes(), self.directory.name == "warm")
