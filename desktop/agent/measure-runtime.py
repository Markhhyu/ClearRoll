#!/usr/bin/env python3
"""Measure the packaged CLI/MCP boundary and the existing native status RPC."""

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter


def sample(command, message, env, runs, valid):
    times = []
    for _ in range(runs):
        start = perf_counter()
        reply = subprocess.run(command, input=message, env=env, check=True, capture_output=True,
                               text=True, encoding="utf-8", timeout=30)
        times.append((perf_counter() - start) * 1000)
        lines = [json.loads(line) for line in reply.stdout.splitlines() if line]
        assert valid(lines), lines
    return round(sorted(times)[math.ceil(len(times) * 0.95) - 1], 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True, help="Staged Windows app with its agents directory")
    parser.add_argument("--runs", type=int, default=20)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    app = args.app.resolve()
    exe = app / "clearroll.exe"
    script = app / "agents" / "agent.mjs"
    node = app / "agents" / "node.exe"
    with TemporaryDirectory(prefix="clearroll-runtime-measure-") as profile:
        env = dict(os.environ, APPDATA=profile, XDG_DATA_HOME=profile, CLEARROLL_AGENT_APP=str(exe))
        node_cli = [node, script, "status"]
        native = [exe, "--agent-files"]
        rpc = json.dumps({"id": 1, "method": "status"}) + "\n"
        mcp = [node, script, "mcp"]
        intro = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-06-18"}}) + "\n"
        list_tools = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n"
        print(json.dumps({
            "samples_per_command": args.runs,
            "node_exe_bytes": node.stat().st_size,
            "agent_script_bytes": script.stat().st_size,
            "node_cli_status_p95_ms": sample(node_cli, "", env, args.runs,
                                            lambda rows: len(rows) == 1 and rows[0]["enabled"] is False),
            "existing_native_status_p95_ms": sample(native, rpc, env, args.runs,
                                                   lambda rows: len(rows) == 1 and rows[0]["result"]["enabled"] is False),
            "node_mcp_initialize_and_list_p95_ms": sample(mcp, intro + list_tools, env, args.runs,
                                                         lambda rows: len(rows) == 2 and
                                                         len(rows[1]["result"]["tools"]) == 14),
        }))


if __name__ == "__main__":
    main()
