"""Build the experiment in a fresh copy. Return source bytes, never modify the live editor."""

from hashlib import sha256
from pathlib import Path

DIR = Path(__file__).resolve().parent
ORIGINAL = "dac6306d985be26415ef6a9927bb61d5f6353d88806158413797e2b5ea8526c8"
DRIVER = "303b2a040da38a201b0cada5408b6f1972973fb8155b9fc0bf7854adc884447b"
LEGACY = """    if (!canSaveSidecar(target, deps.processVersions())) return 'skipped';
    const applied = applyClip(clip, target);
    const next = deps.filmStageSidecar(applied);
    if (!clipChanges(clip, target) && next === applied) return 'unchanged';
    await platform().sidecarSave(path, encodeSidecar({ ...next, state: next.state === 'processed' ? 'stale' : next.state }));"""
EXPERIMENT = """    const output = project(clip, target, deps.processVersions(), deps.filmStageSidecar, raw === null);
    if (output === null) return 'unchanged';
    await platform().sidecarSave(path, output);"""


def patch(b):
    if sha256(b).hexdigest() != ORIGINAL:
        raise ValueError("unexpected clipboard implementation")
    s = b.decode()
    old = "import { canSaveSidecar, decodeSidecar, encodeSidecar,"
    new = "import { project } from './projection';\nimport { canSaveSidecar, decodeSidecar,"
    if s.count(LEGACY) != 1 or s.count(old) != 1:
        raise ValueError("entry point")
    return s.replace(LEGACY, EXPERIMENT).replace(old, new).encode()


def generate():
    base = (DIR.parent / "ownership" / "ownership.test.ts").read_bytes()
    if sha256(base).hexdigest() != DRIVER:
        raise ValueError("unexpected fixture")
    lib = base.decode().split("function answer(")[0]
    lib = lib.replace("const routes = ['library', 'sync', 'paste'];", "const routes = ['sync','paste'];")
    lib = lib.replace("...suspect];", "...suspect, " + ",".join(repr(n) for n in EXTRA) + "];")
    return lib.encode() + (DIR / "projection_cases.ts").read_bytes()


EXTRA = (
    "extra",
    "newer",
    "older",
    "mask",
    "turn",
    "activeOnly",
    "rootOnly",
    "noChange",
    "white",
    "pin",
    "shared",
    "conflict",
    "acquired",
)
