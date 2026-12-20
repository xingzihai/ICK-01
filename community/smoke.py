"""Replay the v0.9 four-lane FP32 regression with only Python and Icarus."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from pipe_reduce import NEW, OUT, TB, digest, trace


def icarus():
    """Use PATH first, then the unpacked Linux tools supported by the Makefile."""
    cc, sim = shutil.which("iverilog"), shutil.which("vvp")
    lib = os.environ.get("IVL_DIR")
    if not (cc and sim):
        local = ROOT / "build/eda/usr"
        cc = shutil.which(str(local / "bin/iverilog"))
        sim = shutil.which(str(local / "bin/vvp"))
        lib = local / "lib/x86_64-linux-gnu/ivl"
        if not (cc and sim and lib.is_dir()):
            sys.exit("Install Icarus Verilog and add iverilog and vvp to PATH.")
    if lib:
        return [cc, "-B", lib], [sim, "-M", lib]
    return [cc], [sim]


def main():
    compiler, simulator = icarus()
    golden = json.loads(OUT.read_text())["new"]["rtl_trace"]
    with TemporaryDirectory(prefix="ick-reduce-") as folder:
        vectors = Path(folder) / "cycles.hex"
        # Four lanes commit at N+15 through N+18 after a group is accepted.
        counts = trace(vectors, latency=15, short=False)
        if dict(counts, trace_sha256=digest(vectors)) != golden:
            sys.exit("Generated reference differs from results/pipe_reduce.json (new.rtl_trace).")

        subprocess.run(
            [*compiler, "-g2012", "-s", TB.stem, "-o", "reduce.vvp", NEW, TB],
            cwd=folder, check=True, timeout=60,
        )
        run = subprocess.run(
            [*simulator, "-N", "reduce.vvp"], cwd=folder, timeout=60,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        fields = ("cycles", "groups", "rows", "errors")
        summary = "REDUCE_OK " + " ".join(f"{key}={counts[key]}" for key in fields)
        if run.returncode or summary not in run.stdout.splitlines():
            sys.exit(f"{run.stdout}\nSimulation failed. Expected {summary}")

    print(summary)
    print(f"PASS  {counts['resets']} resets and {counts['errors']} expected fp_error pulses matched.")


if __name__ == "__main__":
    main()
