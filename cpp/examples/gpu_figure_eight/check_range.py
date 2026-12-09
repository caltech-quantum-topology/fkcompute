"""Exhaustive coefficient and root-sample regression for the 4_1 GPU experiment.

Run python check_range.py /path/to/libfk41.so. The CPU oracle packs nonnegative
Laurent coefficients into Python integers by substituting q=2**bits. Its
coefficient budget comes from the exact row sums at q=1. At q=1 the raw state
generating series is 1/((1-x)**2 - x*(1-x) - x**2) = 1/(1-3*x+x**2),
by summing binom(a+b,b) times (x/(1-x))**a * (x**2/(1-x)**2)**b.
"""
import argparse
import ctypes
from pathlib import Path

import numpy as np
import torch

from benchmark import ROOT, coefficients, compute, geometry


def packed_reference(degree):
    previous, row_sum = 0, 1
    for _ in range(degree-1):
        previous, row_sum = row_sum, 3*row_sum-previous
    bits = row_sum.bit_length()
    base = 1 << bits
    # Across this triangle, b*b+b*(degree-1-a-2*b) <= (degree-1)**2/4.
    bias = (degree-1)**2//4
    raw = [0]*degree
    for b in range((degree+1)//2):
        gaussian = 1
        for a in range(degree-2*b):
            shift = a+2*b
            # [a+b choose b] / [a+b-1 choose b] at q=base
            if a:
                gaussian, rem = divmod(gaussian*((1 << (bits*(a+b)))-1),
                                       (1 << (bits*a))-1)
                assert rem == 0
            # Shift x by q**b to make all the geometric factors integral.
            series = [gaussian] + [0]*(degree-1-shift)
            for k in [*range(b+1), *range(a+b+1)]:
                for j in range(1, len(series)):
                    series[j] += series[j-1] << (bits*k)
            for j, packed in enumerate(series):
                raw[shift+j] += packed << (bits*(bias-b*b-b*j))

    result = {}
    for x, packed in enumerate(raw):
        prev = raw[x-1] if x else 0
        q = -bias
        while packed or prev:
            value = (prev & (base-1)) - (packed & (base-1))
            if value:
                result[x, q] = value
            packed >>= bits
            prev >>= bits
            q += 1
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("--openmp-json", type=Path, help="also verify a degree-64 fk_main output")
    args = parser.parse_args()
    launch = ctypes.CDLL(str(args.library.resolve())).fk_evaluate
    launch.argtypes = [ctypes.c_uint] + [ctypes.c_int]*3 + [ctypes.c_void_p]*4
    reference = packed_reference(64)
    if args.openmp_json:
        assert coefficients(args.openmp_json) == reference, "degree-64 OpenMP mismatch"
    assert coefficients(ROOT/"data/4_1.json") == {
        key: v for key, v in reference.items() if key[0] < 11}
    # Directly evaluate the oracle on the largest root grid for each prime.
    _, low, high, primes = geometry(64)
    n = 1 << (high-low).bit_length()
    direct = {}
    indices = np.arange(n)
    for p in primes:
        omega = pow(3, (p-1)//n, p)
        powers = np.array([pow(omega, i, p) for i in range(n)])
        rows = np.zeros((64, n), dtype=np.int64)
        for (x, q), value in reference.items():
            rows[x] += (value % p)*powers[(indices*q) % n] % p
        direct[p] = rows % p
    checked = 0
    for d in range(1, 65):
        low, result, samples, _ = compute(d, launch)
        actual = {(x, low+i): result[x, i] for x, i in zip(*np.nonzero(result))}
        assert actual == {key: v for key, v in reference.items() if key[0] < d}, d
        for p, powers, evaluated in samples:
            assert np.array_equal(direct[p][:d, ::n//len(powers)], evaluated), (d, p)
            checked += evaluated.size
    print(f"Passed degrees 1..64 on {torch.cuda.get_device_name()}; "
          f"{checked} samples; {len(reference)} nonzero coefficients at degree 64.")


if __name__ == "__main__":
    main()
