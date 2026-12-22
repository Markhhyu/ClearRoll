"""Fail closed on changed adapter joins or ambiguous nvidia-smi output."""
from contextlib import contextmanager
from decimal import Decimal, ROUND_CEILING
import re
import subprocess
from unittest.mock import patch

from ladder import check


QUERY = ["nvidia-smi", "--query-gpu=memory.free,utilization.gpu,temperature.gpu",
         "--format=csv,noheader,nounits"]


def normalize(text):
    # Both historical readers need integer fields. Never round a hot card down.
    match = re.fullmatch(r" *(\d+), *(\d+), *(\d+(?:\.\d+)?) *(?:\r?\n)?", text, re.ASCII)
    check(match is not None, "smi format")
    free, util, temp = match.groups()
    degrees = Decimal(temp).to_integral_value(rounding=ROUND_CEILING)
    check(int(free) <= 8192 and int(util) <= 100 and degrees <= 150, "smi range")
    return f"{free},{util},{int(degrees)}"


@contextmanager
def temperature():
    original = subprocess.check_output

    def read(command, *args, **kwargs):
        value = original(command, *args, **kwargs)
        return normalize(value) if command == QUERY else value

    with patch.object(subprocess, "check_output", read):
        yield


def identify(dxgi, discrete, counters, previous):
    """Inputs are local opaque join keys and predicates, never persist adapter IDs."""
    check(len(discrete) == 1, "discrete count")
    key, vendor, model, valid, single_node, uuid_match = discrete[0]
    check(type(key) is type(previous) is int and previous > 0, "key")
    check(all(type(k) is int and k > 0 and type(card) is type(sub) is bool
              for k, card, sub in dxgi) and all(type(k) is int for k in counters), "join types")
    check(key != previous and key > 0 and all(flag is True for flag in
          (vendor, model, valid, single_node, uuid_match)), "Vulkan/NVML")
    check(dxgi and dxgi[0] == (key, True, True) and
          len(set(k for k, _, _ in dxgi)) == len(dxgi), "DXGI")
    check(counters == [key], "PDH")
    return key
