"""Interleave independent synthetic desktop launches, never reopen an image."""
import argparse
from pathlib import Path
import subprocess

import fixture
import pairs

HERE = Path(__file__).resolve().parent


def run(args):
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    fixture.generate(output/"source")
    source = output/"source"/"frame.png"
    arms = {"A":args.original, "B":args.candidate}
    if args.original.samefile(args.candidate):
        raise ValueError("expected separate desktops")
    for edge, count in [(0, 4), (3840, 2)]:
        paths = []
        for i in range(count):
            for label in ("AB" if i % 2 == 0 else "BA"):
                name = f"{label}-{edge}-{i}"
                result = output/(name + ".json")
                command = ["node", HERE/"observe.mjs", arms[label], args.host, output/name, source]
                if edge:
                    command.append(str(edge))
                print("running", name, flush=True)
                with result.open("xb") as f, (output/(name + ".log")).open("xb") as log:
                    subprocess.run(command, stdout=f, stderr=log, check=True, timeout=180)
                data = pairs.read(result)
                if data["longEdge"] != (edge or 2560) or data["retain"] != ("false" if edge else "true"):
                    raise ValueError("unexpected viewport or cache policy")
                paths.append(result)
        pairs.summarize(paths)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("original","candidate","host","output"):
        parser.add_argument(arg, type=Path)
    run(parser.parse_args())
