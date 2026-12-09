"""Exact GPU evaluation experiment for the repository's 4_1 angle parametrization.

Build with nvcc -O3 -arch=sm_120 --shared -Xcompiler=-fPIC evaluate.cu -o /tmp/libfk41.so
(adjust the architecture for your GPU). Run python benchmark.py /tmp/libfk41.so.
The OpenMP reference requires 'make main' in cpp/.
"""
import argparse
import ctypes
import json
import subprocess
import tempfile
from math import comb, prod
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[3]
from fkcompute.infra.cuda import geometry, inverse_ntt


def compute(degree, launch):
    start = perf_counter()
    states, low, high, primes = geometry(degree)
    n = 1 << (high-low).bit_length()
    angles = torch.tensor(states, dtype=torch.int32, device="cuda")
    torch.cuda.synchronize()
    setup = perf_counter()-start
    evaluation = reconstruction = 0
    modulus = 1
    lifted = np.zeros((degree, n), dtype=object)
    samples_by_prime = []
    for p in primes:
        start = perf_counter()
        omega = pow(3, (p-1)//n, p)
        powers = np.array([pow(omega, i, p) for i in range(n)], dtype=np.int64)
        table = torch.tensor(powers, dtype=torch.int32, device="cuda")
        acc = torch.zeros((degree, n), dtype=torch.int64, device="cuda")
        status = launch(p, degree, n, len(states), angles.data_ptr(), table.data_ptr(),
                        acc.data_ptr(), torch.cuda.current_stream().cuda_stream)
        if status:
            raise RuntimeError(f"CUDA launch returned status {status}")
        raw = acc.cpu().numpy() % p
        samples = -raw
        samples[1:] += raw[:-1]
        evaluation += perf_counter()-start
        samples_by_prime.append((p, powers, samples % p))
        start = perf_counter()
        residues = inverse_ntt(samples, powers, low, p)
        delta = ((residues - lifted) * pow(modulus, -1, p)) % p
        lifted += modulus*delta
        modulus *= p
        reconstruction += perf_counter()-start
    start = perf_counter()
    lifted[lifted > modulus//2] -= modulus
    reconstruction += perf_counter()-start
    return low, lifted, samples_by_prime, (setup, evaluation, reconstruction)


def coefficients(path):
    return {(r["x"][0], t["q"]): int(t["c"]) for r in json.loads(path.read_text())["terms"]
            for t in r["q_terms"] if int(t["c"])}


def verify(reference, low, result, samples):
    actual = {(int(x), low+int(q)): result[x, q] for x, q in zip(*np.nonzero(result))}
    if actual != reference:
        raise ValueError("Integer coefficients differ from reference")
    for p, powers, evaluated in samples:
        indices = np.arange(len(powers))
        expected = np.zeros_like(evaluated)
        for (x, q), value in reference.items():
            expected[x] += (value % p) * powers[(indices*q) % len(powers)] % p
        if not np.array_equal(expected % p, evaluated):
            raise ValueError("Evaluation samples differ from reference")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("--degrees", type=int, nargs="+", default=[11, 21, 31])
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if min(args.degrees) < 1 or max(args.degrees) > 64 or min(args.threads, args.repeats) < 1:
        parser.error("degrees must be 1..64 and threads/repeats must be positive")
    launch = ctypes.CDLL(str(args.library.resolve())).fk_evaluate
    launch.argtypes = [ctypes.c_uint] + [ctypes.c_int]*3 + [ctypes.c_void_p]*4
    fixture = (ROOT/"data/4_1_ilp.csv").read_text().splitlines()
    print(torch.cuda.get_device_name())
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp)/"input", Path(tmp)/"reference"
        for d in args.degrees:
            fixture[0], fixture[6] = f"{d},", f"{d-0.5},-1.0,-2.0,"
            src.with_suffix(".csv").write_text("\n".join(fixture)+"\n")
            cpu = []
            gpu = []
            for _ in range(args.repeats):
                start = perf_counter()
                subprocess.run([ROOT/"cpp/fk_main", src, dst, "--threads", str(args.threads)],
                               check=True, stdout=subprocess.DEVNULL)
                cpu.append(perf_counter()-start)
            reference = coefficients(dst.with_suffix(".json"))
            if d == 11 and reference != coefficients(ROOT/"data/4_1.json"):
                raise ValueError("OpenMP output differs from checked-in fixture")
            compute(d, launch)  # warm CUDA context and allocator
            for _ in range(args.repeats):
                start = perf_counter()
                low, result, samples, phases = compute(d, launch)
                gpu.append((*phases, perf_counter()-start))
            verify(reference, low, result, samples)
            print(f"d={d} coefficients={len(reference)} roots={result.shape[1]} primes={len(samples)} "
                  f"setup/eval/reconstruct/total_ms={np.round(1000*np.median(gpu, axis=0), 2)} "
                  f"OpenMP_CLI_ms={1000*median(cpu):.2f}", flush=True)


if __name__ == "__main__":
    main()
