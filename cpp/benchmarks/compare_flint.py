"""Time two CPU fk_main builds on identical prepared ILP CSVs and check their outputs."""

import argparse
import csv
import json
import os
from pathlib import Path
import random
from statistics import median
import subprocess
import tempfile
from time import perf_counter


def read_result(path):
    with path.open() as stream:
        result = json.load(stream)
    for term in result["terms"]:
        term["q_terms"].sort(key=lambda entry: entry["q"])
    result["terms"].sort(key=lambda term: term["x"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    if min(args.threads, args.repeats) < 1:
        parser.error("threads and repeats must be positive")

    binaries = {"baseline": args.baseline.resolve(), "candidate": args.candidate.resolve()}
    schedule = [(path, repeat) for path in args.inputs for repeat in range(args.repeats)]
    rng = random.Random(args.seed)
    rng.shuffle(schedule)
    timings = {}
    env = {**os.environ, "OMP_NUM_THREADS": str(args.threads)}
    with tempfile.TemporaryDirectory() as tmp, args.csv.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("input", "repeat", "threads", "binary", "elapsed_ms", "points"))
        for path, repeat in schedule:
            pair = []
            for which in rng.sample(list(binaries), 2):
                output = Path(tmp) / which
                command = [binaries[which], path.with_suffix(""), output, "--threads", str(args.threads)]
                start = perf_counter()
                run = subprocess.run(command, env=env, capture_output=True, text=True, check=True)
                elapsed = (perf_counter() - start) * 1000
                points = next(int(line.split()[-1]) for line in run.stdout.splitlines()
                              if line.startswith("Total points:"))
                pair.append((points, read_result(output.with_suffix(".json"))))
                writer.writerow((path, repeat, args.threads, which, elapsed, points))
                timings.setdefault((path, which), []).append(elapsed)
            if pair[0] != pair[1]:
                raise ValueError(f"Different points count, coefficients, or metadata for {path}")
    print("input,baseline_ms,candidate_ms,speedup")
    for path in args.inputs:
        old, new = (median(timings[path, key]) for key in binaries)
        print(f"{path.stem},{old:.3f},{new:.3f},{old/new:.2f}")


if __name__ == "__main__":
    main()
