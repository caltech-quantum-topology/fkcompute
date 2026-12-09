"""Exact CUDA evaluation for the validated figure-eight state sum."""
import ctypes
from importlib.resources import files
from math import comb, prod
from pathlib import Path

import numpy as np

PRIMES = (998244353, 469762049, 167772161, 1224736769)  # primitive generator 3 for each


def geometry(degree):
    # After extracting x^(1/2), each (a,b) contributes x^(a+2b) q^(-b²)
    # [a+b choose b]_q times inverse factors for k=-b..0 and -b..a.
    states = []
    low = high = bound = 0
    for b in range((degree-1)//2 + 1):
        for a in range(degree-2*b):
            states.append((a, b))
            cap = degree-1-a-2*b
            low = min(low, -b*b-b*cap)
            high = max(high, -b*b+a*b+a*cap)
            factors = a+2*b+2
            # At q=1 the unsigned x-row sum dominates every coefficient.
            # Consecutive nonnegative rows are subtracted by the final x-1.
            bound += comb(a+b, b) * comb(cap+factors-1, factors-1)
    primes = []
    for p in PRIMES:
        primes.append(p)
        if prod(primes) > 2*bound:
            break
    else:
        raise ValueError("Coefficient bound exceeds available CRT modulus")
    return states, low, high, primes


def inverse_ntt(samples, powers, low, p):
    n = len(powers)
    idx = np.arange(n)
    ordered = np.zeros_like(idx)
    for bit in range(n.bit_length()-1):
        ordered = 2*ordered + ((idx >> bit) & 1)
    values = ((samples * powers[(-low*idx) % n]) % p)[:, ordered].copy()
    step = 2
    while step <= n:
        blocks = values.reshape(values.shape[0], -1, step)
        half = step//2
        left = blocks[:, :, :half].copy()
        right = blocks[:, :, half:] * powers[-np.arange(half)*(n//step)] % p
        blocks[:, :, :half] = (left+right) % p
        blocks[:, :, half:] = (left-right) % p
        step *= 2
    return values * pow(n, -1, p) % p


class CudaUnavailable(RuntimeError):
    """The optional backend cannot execute this prepared input."""


def supports_figure_eight(path, degree):
    if not 1 <= degree <= 64:
        return False
    # Match the serialized assignment matrices, crossings, and truncation triangle.
    # The current solver may also emit the redundant inequality 2+4a+8b >= 0.
    rows = Path(path).read_text().splitlines()
    expected = [
        f"{degree},", "1,", "0,", "1,1,2,3,1,1,2,3,", "0,0,", "0,0,0,0,0,0,0,0,",
        f"{degree-0.5},-1.0,-2.0,", "/",
    ]
    assignments = ["0,0,0,", "0,1,0,", "0,1,0,", "0,0,0,", "0,0,0,",
                   "0,1,0,", "0,0,0,", "0,0,0,", "0,1,0,", "0,1,0,"] + ["-1,0,-1,"]*5
    return rows in (expected + ["/"] + assignments,
                    expected + ["2,4,8,", "/"] + assignments)


def compute_cuda(path, degree):
    if not supports_figure_eight(path, degree):
        raise CudaUnavailable("CUDA supports the prepared figure-eight (4_1) state sum at degrees 1 through 64.")
    try:
        library = ctypes.CDLL(str(files("fkcompute_cuda").joinpath("libfk41.so")))
    except (ImportError, OSError) as exc:
        raise CudaUnavailable(f"CUDA helper unavailable in this Python environment: {exc}") from exc
    library.fk_cuda_probe.restype = ctypes.c_char_p
    error = library.fk_cuda_probe()
    if error:
        raise CudaUnavailable("CUDA device unavailable: " + error.decode())

    evaluate = library.fk_evaluate_host
    evaluate.restype = ctypes.c_char_p
    evaluate.argtypes = [ctypes.c_uint] + [ctypes.c_int]*3 + [ctypes.c_void_p]*3
    states, low, high, primes = geometry(degree)
    angles = np.array(states, dtype=np.int32)
    n = 1 << (high-low).bit_length()
    lifted = np.zeros((degree, n), dtype=object)
    modulus = 1
    for p in primes:
        omega = pow(3, (p-1)//n, p)
        powers = np.array([pow(omega, i, p) for i in range(n)], dtype=np.int64)
        table = powers.astype(np.uint32)
        raw = np.empty((degree, n), dtype=np.int64)
        error = evaluate(p, degree, n, len(states), angles.ctypes.data, table.ctypes.data, raw.ctypes.data)
        if error:
            raise RuntimeError("CUDA evaluation failed: " + error.decode())
        raw %= p
        samples = -raw
        samples[1:] += raw[:-1]
        residues = inverse_ntt(samples, powers, low, p)
        lifted += modulus * (((residues-lifted) * pow(modulus, -1, p)) % p)
        modulus *= p
    lifted[lifted > modulus//2] -= modulus
    terms = []
    for x, row in enumerate(lifted):
        terms.append({"x": [x], "q_terms": [
            {"q": low+int(i), "c": str(row[i])} for i in np.flatnonzero(row)[::-1]
        ]})
    return {"terms": terms, "metadata": {"num_x_variables": 1, "max_x_degrees": [degree-1],
                                         "overall_x_powers": [0.5], "overall_q_power": 0,
                                         "storage_type": "modular"}}
