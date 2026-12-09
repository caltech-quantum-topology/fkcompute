"""Compare exact FLINT and CUDA results and time both versions on prepared ILPs."""

import argparse
import csv
import ctypes
import hashlib
import importlib.util
import json
from pathlib import Path
import random
import subprocess
import tempfile
from time import perf_counter
from unittest.mock import patch

from fkcompute.infra import cuda


def digest(result):
    metadata = result["metadata"].copy()
    metadata.pop("storage_type")
    if "overall_q_power" in metadata:
        metadata["overall_q_power"] = float(metadata["overall_q_power"])
    if "overall_x_powers" in metadata:
        metadata["overall_x_powers"] = list(map(float, metadata["overall_x_powers"]))
    data = json.dumps([metadata, result["terms"]], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--before-python", type=Path, required=True, help="Baseline infra/cuda.py")
    for version in ("before", "after"):
        parser.add_argument(f"--{version}-bin", type=Path, required=True)
        parser.add_argument(f"--{version}-library", type=Path, required=True, help="Path to libfk41.so")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    if min(args.threads, args.repeats) < 1:
        parser.error("threads and repeats must be positive")
    spec = importlib.util.spec_from_file_location("fkcompute.infra.baseline_cuda", args.before_python)
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    versions = {
        "before": (baseline, args.before_bin.resolve(), args.before_library.resolve()),
        "after": (cuda, args.after_bin.resolve(), args.after_library.resolve()),
    }
    rng = random.Random(3217)
    with tempfile.TemporaryDirectory() as tmp, args.csv.open("w", newline="") as stream:
        output = Path(tmp) / "result"
        packages = {}
        libraries = []
        for version, (_, _, lib_path) in versions.items():
            # The optional wheel always uses this basename.
            directory = Path(tmp) / version
            directory.mkdir()
            (directory / "libfk41.so").symlink_to(lib_path)
            packages[version] = directory
            library = ctypes.CDLL(str(lib_path))
            library.fk_cuda_probe.restype = ctypes.c_char_p
            if error := library.fk_cuda_probe():
                raise RuntimeError(error.decode())
            libraries.append(library)
        writer = csv.writer(stream)
        writer.writerow(("case", "backend", "version", "repeat", "ms", "points", "digest"))
        for path in args.inputs:
            with path.open() as ilp:
                degree = int(ilp.readline().split(",")[0])
            expected = None
            for repeat in range(args.repeats):
                jobs = [(backend, version) for backend in ("cpu", "cuda") for version in versions]
                rng.shuffle(jobs)
                for backend, version in jobs:
                    module, binary, _ = versions[version]
                    points = ""
                    if backend == "cpu":
                        command = [binary, path.with_suffix(""), output, "--threads", str(args.threads)]
                        start = perf_counter()
                        run = subprocess.run(command, text=True, capture_output=True, check=True)
                        elapsed = perf_counter() - start
                        points = int(next(line.split()[-1] for line in run.stdout.splitlines()
                                          if line.startswith("Total points:")))
                        result = json.loads(output.with_suffix(".json").read_text())
                    else:
                        with patch.object(module, "binary_path", return_value=str(binary)), \
                             patch.object(module, "files", return_value=packages[version]):
                            start = perf_counter()
                            result = module.compute_cuda(path, degree)
                            elapsed = perf_counter() - start
                    actual = digest(result)
                    if expected is not None and expected != actual:
                        raise ValueError(f"Result mismatch for {path.stem} on {backend} ({version})")
                    expected = actual
                    writer.writerow((path.stem, backend, version, repeat, round(elapsed*1000, 3),
                                     points, actual))
                    stream.flush()


if __name__ == "__main__":
    main()
