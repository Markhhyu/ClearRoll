"""Fail closed on missing, unexpected, truncated or mixed Linux synchronization records."""

import re
from pathlib import Path

from build_pair import require

HAZARD = "SYNC-HAZARD-READ-AFTER-WRITE"
ORDER = (("main", "batched"), ("main", "sync"), ("delta", "batched"), ("delta", "sync"))
ACTIVE = "WARNING-CreateInstance-status-message"
CACHE = "WARNING-cache-file-error"
HEX = r"0x[0-9a-fA-F]+"
HAZARD_PATTERN = re.compile(
    rf"{HAZARD}\(ERROR / SPEC\): msgNum: -?\d+ - Validation Error: \[ {HAZARD} \] "
    rf"Object 0: handle = (?P<buf>{HEX}), type = VK_OBJECT_TYPE_BUFFER; \| MessageID = {HEX} \| "
    r"vkCmdDispatch\(\):\s+Hazard READ_AFTER_WRITE for VkBuffer (?P=buf)\[\] "
    rf"in VkCommandBuffer {HEX}\[\], VkPipeline {HEX}\[\], and VkDescriptorSet {HEX}\[\], "
    r"type: VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, binding #0 index 0\. "
    r"Access info \(usage: SYNC_COMPUTE_SHADER_SHADER_STORAGE_READ, prior_usage: SYNC_COPY_TRANSFER_WRITE, "
    r"write_barriers: 0, command: vkCmdFillBuffer, seq_no: \d+, reset_no: \d+\)\."
)
ENABLE = re.compile(r"Current Enables: VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION(?:_EXT)?\.")


def info_prefix(tag):
    return rf"{tag}\(INFO / SPEC\): msgNum: -?\d+ - Validation Information: \[ {tag} \] "


def objects(lines, handle, kind):
    require(handle and int(handle, 16) > 0, "null handle")
    require(lines == ["Objects: 1", f"[0] {handle}, type: {kind}, name: NULL"], "missing or wrong object")


def activation(lines, folder):
    require(len(lines) == 6, "incomplete layer status")
    active = re.fullmatch(
        info_prefix(ACTIVE) + rf"Object 0: handle = ({HEX}), type = VK_OBJECT_TYPE_INSTANCE; "
        rf"\| MessageID = {HEX} \| vkCreateInstance\(\):\s+Khronos Validation Layer Active:",
        lines[0],
    )
    require(active is not None, "bad instance message")
    require(
        lines[1].replace("\\", "/") == f"Settings File: Found at {folder}/vk_layer_settings.txt "
        "specified by default location (current working directory).",
        "settings from other arm",
    )
    require(ENABLE.fullmatch(lines[2]) and lines[3] == "Current Disables: None.", "sync not proven")
    objects(lines[4:], active[1], 1)


def cache_notice(lines, folder):
    # Known INFO from an empty cache. Never tolerate a validation warning or error.
    require(len(lines) == 2 and lines[1] == "Objects: 0", "invalid cache details")
    pat = (
        info_prefix(CACHE)
        + rf"\| MessageID = {HEX} \| vkCreateDevice\(\):\s+Cannot open shader validation cache at "
    )
    pat += (
        re.escape(str(folder)) + r"/shader_validation_cache-\d+\.bin for reading \(it may not exist yet\)"
    )
    require(re.fullmatch(pat, lines[0]), "unsupported cache message")


def parse_layer(data, folder):
    require(data.endswith(b"\n") and 0 < len(data) < 2**20, "empty, partial or oversized layer log")
    events = []
    for line in data.decode("utf8").split("\n"):
        if not line.strip():
            continue
        if not line[0].isspace():
            events.append([])
        require(events, "orphaned lines")
        events[-1].append(line.strip())
    require(events, "no layer records")
    activation(events[0], folder)
    errors = []
    cache = False
    for lines in events[1:]:
        if lines[0].startswith(CACHE) and not cache and not errors:
            cache_notice(lines, folder)
            cache = True
        else:
            match = HAZARD_PATTERN.fullmatch(lines[0])
            require(match is not None, "unrecognized Vulkan diagnostic")
            objects(lines[1:], match["buf"], 9)
            errors.append("\n".join(lines))
    return errors


def check_arm(folder, mode, code, out, err, layer):
    require(type(code) is int and code == 0 and out == b"", "smoke exit or unexpected stdout")
    expected = f"vulkan dispatch: {mode}\n" + "snapshot begin\nsnapshot end\n" * 4
    require(mode in ("batched", "sync") and err == expected.encode(), "dispatch or readback evidence")
    return parse_layer(layer, Path(folder))


def classify(records, programs):
    require([(r["program"], r["mode"]) for r in records] == list(ORDER), "wrong arm roster")
    require(programs["main"]["exe"] != programs["delta"]["exe"], "paired executable reused")
    require(programs["main"]["resources"] == programs["delta"]["resources"], "nonidentical resources")
    require(len({r["folder"] for r in records}) == len(ORDER), "reused output")
    for r in records:
        require(r["identity"] == programs[r["program"]], "arm identity")
        errors = check_arm(r["folder"], r["mode"], r["exit"], r["stdout"], r["stderr"], r["layer"])
        if (r["program"], r["mode"]) == ORDER[0]:
            positive = errors
        else:
            require(not errors, "hazard in a negative control")
    return {
        "verdict": "reproduced_and_removed" if positive else "not_reproduced",
        "hazards": len(positive),
        "first": positive[0] if positive else None,
    }
