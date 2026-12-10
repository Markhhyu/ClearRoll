#!/usr/bin/env python3
"""Run a minimal ONNX identity model with a real, dynamically loaded runtime."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def integer(field, value):
    # This fixture uses only one-byte unsigned protobuf varints.
    return bytes([field << 3, value])


def message(field, value):
    return bytes([field << 3 | 2, len(value)]) + value


def identity_model():
    # ModelProto > GraphProto > NodeProto and ValueInfoProto
    shape = message(1, integer(1, 1)) + message(1, integer(1, 3))
    tensor = message(1, integer(1, 1) + message(2, shape))
    node = message(1, b"input") + message(2, b"output") + message(4, b"Identity")
    graph = (message(1, node) + message(2, b"identity")
             + message(11, message(1, b"input") + message(2, tensor))
             + message(12, message(1, b"output") + message(2, tensor)))
    return integer(1, 8) + message(7, graph) + message(8, integer(2, 13))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner", required=True, type=Path)
    parser.add_argument("--runtime", type=Path, help="Explicit runtime directory. Omit to use the system loader.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="clearroll-ort-") as root:
        model = Path(root) / "identity.onnx"
        model.write_bytes(identity_model())
        command = [str(args.runner.resolve()), str(model)]
        if args.runtime is not None:
            command.append(str(args.runtime.resolve()))
        subprocess.run(command, check=True, timeout=30)


if __name__ == "__main__":
    main()
