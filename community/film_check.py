"""Recalculate the closing comparison in Paper and Silicon, without a simulator."""

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def compare(summary, grids):
    runs = summary["runs"]
    original, split = (runs[name] for name in ("control", "compact"))
    for name in ("control", "compact"):
        if runs[name]["iterations"] != 5:
            raise ValueError(f"{name} is not a five-iteration run")
        if grids[name]["summary"]["log_overflow"] != runs[name]["overflow"]:
            raise ValueError(f"{name} and its map disagree on global routing overflow")

    # Compare the same workload in both designs. Only the input network is counted.
    def change(job):
        before = original["job_nJ"][job]
        after = split["job_nJ"][job]
        return f"{before:,.2f} -> {after:,.2f} nJ ({(after / before - 1):+.2%})"

    # One bar per occupied bin, even when both routing directions overflow.
    horizontal, vertical = (grids["compact"][axis]["heat"] for axis in "HV")
    bins = [a + b for row, col in zip(horizontal, vertical, strict=True)
            for a, b in zip(row, col, strict=True)]
    before, after = original["overflow"], split["overflow"]
    return [
        f"02:29  Job 12   1 cluster  x 1 token   {change(12)}",
        f"02:33  Job  0   8 clusters x 8 tokens  {change(0)}",
        f"02:36  Preferred directions   {sum(bins):,} in {sum(x > 0 for x in bins)} bins",
        f"02:41  All directions (logs)  {before:,} -> {after:,} ({after / before:.2f}x)",
    ]


def main():
    def result(stem):
        return json.loads((ROOT / "results" / f"{stem}.json").read_text(encoding="utf-8"))

    print("v0.10   control -> compact   |   Estimated input distribution only")
    for line in compare(result("spine")["summary"], result("spine_grid")["designs"]):
        print(line)


if __name__ == "__main__":
    main()
