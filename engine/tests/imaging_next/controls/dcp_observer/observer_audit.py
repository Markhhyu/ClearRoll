"""Replay the Windows observer diagnostics in addition to the full X/T gate."""

import argparse
import math
import re
import sys
from pathlib import Path

import dc_sentinel
from extras import KERNELS, OBSERVATIONS, extend, require

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dcp_path"))
try:
    import dcp_path
    from dcp_fixture import canonical, ifd, local, parse, read
finally:
    del sys.path[0]

DIAGNOSTICS = {
    "vulkan_allocation": "bytes allocation_bytes memory_type memory_flags heap allocate_ms",
    "vulkan_batch": "dispatches elapsed_ms",
    "vulkan_pipeline": "bindings create_ms",
    "vulkan_staging_trim": "freed_bytes upload_staging_bytes read_staging_bytes",
    "vulkan_transfer": "bytes elapsed_ms upload_staging_bytes read_staging_bytes",
    "vulkan_transfer_ring": "bytes chunks dedicated_queue",
}
BINDINGS = (4, 4, 5, 6, 7, 3)
DEVICE_FAILURE = re.compile(
    r"\b(?:device[_\s-]*lost|vk_error\w*|out[_\s-]*of[_\s-]*(?:(?:device|host)[_\s-]*)?memory)\b"
    r"|VUID-|SYNC-HAZARD-|(?:vk[_\s-]*)?result[^\r\n\d-]*-[1-9]\d*\b",
    re.IGNORECASE,
)


def healthy(value, diagnostic=False):
    if isinstance(value, dict):
        for key, item in value.items():
            if re.fullmatch(r"(?:vk[_\s-]*)?result", key, re.IGNORECASE):
                if type(item) in (float, int):
                    require(item >= 0 and math.isfinite(item), "negative device status")
                if isinstance(item, str):
                    require(not re.match(r"\s*-\s*[1-9]", item), "negative device status")
            if diagnostic or item is not False:
                healthy(key, diagnostic)
            healthy(item, diagnostic)
    elif isinstance(value, list):
        for item in value:
            healthy(item, diagnostic)
    elif isinstance(value, str):
        if diagnostic:
            require(not dc_sentinel.BAD.search(value), "escaped diagnostic")
        require(not DEVICE_FAILURE.search(value), "device diagnostic")
    elif isinstance(value, float):
        require(math.isfinite(value), "non-finite metadata")


def pipeline(arm, receipt, data, inputs):
    """Shader creation in a cold process corroborates the independent per-install dispatch trace."""
    err = data.decode("utf8")
    healthy(receipt)
    healthy(err)
    dc_sentinel.inspect(arm, receipt["rpc"], err, inputs)
    lines = err[:-2].split("\r\n")
    require(len(data) < 1024 * 1024 and lines.count("vulkan dispatch: batched") == 1, "dispatch")
    shaders = []
    bayer = []
    for line in lines:
        if line == "vulkan dispatch: batched" or line.startswith("clearroll-host error: request #12 "):
            continue
        info = parse(line.encode())
        require(type(info) is dict and bool(info) and next(iter(info)) in DIAGNOSTICS, "diagnostic")
        healthy(info, diagnostic=True)
        kind = next(iter(info))
        fields = DIAGNOSTICS[kind]
        if kind == "vulkan_batch" and info[kind] == "budget":
            fields = "pixels submit_ms dispatches"
        require(set(info) == {kind, *fields.split()}, "diagnostic fields")
        if kind != "vulkan_pipeline":
            continue
        name = info["vulkan_pipeline"]
        n = info["bindings"]
        ms = info["create_ms"]
        require(
            isinstance(name, str)
            and name
            and type(n) is int
            and n > 0
            and type(ms) in (int, float)
            and math.isfinite(ms)
            and ms >= 0,
            "shader metadata",
        )
        shaders.append(name)
        if name.startswith("spk_bayer_"):
            bayer.append((name, n))
    expected = list(zip(KERNELS, BINDINGS, strict=True)) if any(OBSERVATIONS[arm]) else []
    require(bool(shaders) and bayer == expected, "unexpected Bayer pipeline")
    return shaders


def profile_matches(source, sidecar, observed):
    """Only these synthetic 50708 values. Never infer compatibility from 'applied' or the filename."""

    def identity(blob):
        field = ifd(blob).get(50708)
        require(field is not None and field[0] == 2, "missing camera identity")
        raw = field[1]
        require(raw.endswith(b"\0") and b"\0" not in raw[:-1] and raw[:-1].strip(), "empty camera identity")
        return raw[:-1].decode("ascii")

    expected = identity(source)
    actual = identity(sidecar)
    require(observed == actual, "sidecar metadata drift")
    return actual == expected


def gate_profiles(inputs, root):
    """Gw is a negative control. It is deliberately excluded from causal comparisons."""
    source = read(inputs / "source.dng")
    controls = {}
    for mode in ("X", "T"):
        for arm, filename in (
            ("Cplus", "active.dcp"),
            ("Gplus", "active.dcp"),
            ("Gz", "identity.dcp"),
            ("Gw", "wrong.dcp"),
        ):
            receipt = parse(read(root / mode / arm / "receipt.json"))
            actual = receipt["rpc"][1]["reply"]["result"]["metadata"]["profile"]["unique_camera_model"]
            match = profile_matches(source, read(inputs / filename), actual)
            require(match == (arm != "Gw"), "wrong 50708 result")
            require(controls.setdefault(arm, match) == match, "X/T profile")
    return controls


def audit(inputs, root):
    """Does not establish software provenance, process isolation or device health."""
    inputs, root = local(inputs), local(root)
    result = dcp_path.verify(inputs, root)
    refs = {}
    shaders = {}
    for mode, device in result["device"].items():
        require(
            device["vulkan_api_version"] == "1.2" and device["math_mode"].startswith("Vulkan probe passed"),
            "device",
        )
        for arm, observations in OBSERVATIONS.items():
            path = root / mode / arm
            rec = parse(read(path / "receipt.json"))
            actual = pipeline(arm, rec, read(path / "stderr.bin"), inputs)
            require(shaders.setdefault(arm, actual) == actual, "X/T pipeline change")
            if mode == "T":
                extend(refs, arm, [parse(read(path / "T" / f"{i}.json")) for i in range(len(observations))])
    require(set(refs) == {"gpu", "cpu"}, "paths")
    return dict(
        result, observer={"words": refs, "pipelines": shaders, "same_50708": gate_profiles(inputs, root)}
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("root", type=Path)
    options = parser.parse_args()
    sys.stdout.buffer.write(canonical(audit(options.inputs, options.root)) + b"\n")
