#!/usr/bin/env python3
"""Estimate pi using only the Python standard library; optional Slurm TUI progress."""
import argparse
import json
import os
from pathlib import Path
import random
import tempfile
import time


def report_progress(completed, total):
    target = os.environ.get("SLURM_TUI_PROGRESS_FILE")
    if not target:
        return
    path = Path(target)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".progress-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"completed={completed}\ntotal={total}\nmessage=Sampling\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, required=True)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if args.samples <= 0:
        parser.error("--samples must be positive")
    rng = random.Random(args.seed)
    inside = 0
    interval = max(1, args.samples // 20)
    start = time.monotonic()
    report_progress(0, args.samples)
    for i in range(1, args.samples + 1):
        x, y = rng.random(), rng.random()
        inside += x*x + y*y <= 1.0
        if i % interval == 0 or i == args.samples:
            report_progress(i, args.samples)
    print(json.dumps({"samples": args.samples, "seed": args.seed,
                      "pi_estimate": 4 * inside / args.samples,
                      "elapsed_seconds": time.monotonic() - start}))


if __name__ == "__main__":
    main()
