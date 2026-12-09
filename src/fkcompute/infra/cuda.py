"""Finite-field evaluation and integer reconstruction of FK state sums."""
import ctypes
import subprocess
import tempfile
from importlib.resources import files
from math import comb, isqrt, prod
from pathlib import Path

import numpy as np

from .binary import binary_path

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
    try:
        library = ctypes.CDLL(str(files("fkcompute_cuda").joinpath("libfk41.so")))
    except (ImportError, OSError) as exc:
        raise CudaUnavailable(f"CUDA helper unavailable in this Python environment: {exc}") from exc
    library.fk_cuda_probe.restype = ctypes.c_char_p
    error = library.fk_cuda_probe()
    if error:
        raise CudaUnavailable("CUDA device unavailable: " + error.decode())

    if not supports_figure_eight(path, degree):
        try:
            return compute_generic(path, library)
        except MemoryError as exc:
            raise CudaUnavailable("Insufficient host memory for exact CUDA reconstruction.") from exc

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


def _normalize_state(data, degree, components):
    """Normalize negative Gaussian binomials and bound the truncated Laurent support."""
    sign, monomial = data[:2]
    shifts = data[2 : 2 + components]
    if any(x >= degree for x in shifts):
        return None
    max_k = 0
    factors = []
    lo = hi = monomial
    weight = 1
    extent = [0] * components
    for pos in range(2 + components, len(data), 6):
        c, n, k, length, start, inverse = data[pos : pos + 6]
        if k < 0 or (n >= 0 and k > n):
            return None  # zero binomial annihilates this state
        if n < 0:
            displacement = n * k - k * (k - 1) // 2
            lo += displacement
            hi += displacement
            monomial += displacement
            if k % 2:
                sign = -sign
            n = -n + k - 1
        k = min(k, n - k)
        hi += k * (n - k)
        weight *= comb(n, k)
        length = max(0, length)
        cap = degree - 1 - shifts[c]
        if length:
            extent[c] = cap if inverse else min(cap, extent[c] + length)
            used = cap if inverse else min(cap, length)
            lo += used * min(0, start)
            hi += used * max(0, start + length - 1)
            weight *= comb(length + cap, cap) if inverse else 2**length
        max_k = max(max_k, k)
        factors.extend((c, n, k, length, start, inverse))
    return [sign, monomial, *shifts, *factors], lo, hi, weight, extent, max_k


def state_plan(path):
    """Export the same lattice points, monomials and crossing factors used by OpenMP."""
    with tempfile.TemporaryDirectory(prefix="fk_states_") as folder:
        output = Path(folder) / "states"
        process = subprocess.run(
            [
                binary_path("fk_main"),
                str(Path(path).with_suffix("")),
                str(output),
                "--export-states",
            ],
            text=True,
            capture_output=True,
        )
        if process.returncode and "Unknown option: --export-states" in process.stderr:
            raise CudaUnavailable("Rebuild fk_main with CUDA state-export support.")
        if process.returncode:
            raise RuntimeError("FK state enumeration failed: " + process.stderr.strip())
        with output.open() as stream:
            degree, components, crossings = map(int, next(stream).split())
            states = []
            q_min = q_max = bound = max_k = 0
            xmin = [degree] * components
            xmax = [-float("inf")] * components
            for line in stream:
                if line.startswith("offsets "):
                    offsets = list(map(float, line.split()[1:]))
                    break
                normalized = _normalize_state(
                    list(map(int, line.split())), degree, components
                )
                if normalized is None:
                    continue
                descriptor, lo, hi, weight, extent, width = normalized
                states.append(descriptor)
                max_k = max(max_k, width)
                q_min, q_max = min(q_min, lo), max(q_max, hi)
                bound += 2 * weight  # includes multiplication by x_0 - 1
                for c, x in enumerate(descriptor[2 : 2 + components]):
                    xmin[c] = min(xmin[c], x)
                    xmax[c] = max(xmax[c], min(degree - 1, x + extent[c] + int(c == 0)))
            else:
                raise ValueError("Incomplete FK state export")
    shape = [int(b - a + 1) for a, b in zip(xmin, xmax)] if states else []
    roots = 1 << (q_max - q_min).bit_length()
    for state in states:
        state[1] %= roots
        for c in range(components):
            state[2 + c] -= xmin[c]
    return (
        degree,
        components,
        crossings,
        offsets,
        states,
        xmin,
        shape,
        q_min,
        roots,
        bound,
        max_k,
    )


def transform_primes(roots):
    """Yield distinct primes and roots of exact order for signed CRT."""
    for p in PRIMES:
        if (p - 1) % roots == 0:
            yield p, pow(3, (p - 1) // roots, p)
    # Generate additional primes when the coefficient certificate requires them.
    step = max(2, roots)
    for m in range(((1 << 30) - 2) // step, 0, -1):
        p = m * step + 1
        if p in PRIMES or any(p % d == 0 for d in range(3, isqrt(p) + 1, 2)):
            continue
        if roots == 1:
            yield p, 1
            continue
        for base in range(2, p):
            omega = pow(base, m, p)
            if pow(omega, roots // 2, p) != 1:
                yield p, omega
                break


def compute_generic(path, library):
    evaluate = getattr(library, "fk_shared_states_host", None)
    shared_factors = evaluate is not None
    if not shared_factors:
        try:
            evaluate = library.fk_states_host
        except AttributeError as exc:
            raise CudaUnavailable(
                "Install the matching CUDA helper with generic state support."
            ) from exc
    evaluate.argtypes = [ctypes.c_uint] + [ctypes.c_int] * 8 + [ctypes.c_void_p] * 4
    evaluate.restype = ctypes.c_char_p
    (
        degree,
        components,
        crossings,
        offsets,
        states,
        origin,
        shape,
        low,
        roots,
        bound,
        k,
    ) = state_plan(path)
    result = {
        "terms": [],
        "metadata": {
            "num_x_variables": components,
            "max_x_degrees": [degree - 1] * components,
            "overall_q_power": offsets[0],
            "overall_x_powers": offsets[1:],
            "storage_type": "modular",
        },
    }
    if not states:
        return result
    rows = prod(shape)
    workspace = sum(shape) + k + 1
    if max(rows, roots, workspace) >= 2**31:
        raise CudaUnavailable(
            "Requested transform or component grid exceeds CUDA indexing capacity."
        )
    descriptors = np.array(states, dtype=np.int32)
    sizes = np.array([*shape, *np.cumsum([0, *shape[:-1]])], dtype=np.int32)
    batch_size = 512 if shared_factors else 64
    lifted = np.zeros((rows, roots), dtype=object)
    modulus = 1
    for p, omega in transform_primes(roots):
        powers = np.array([pow(omega, i, p) for i in range(roots)], dtype=np.int64)
        table = powers.astype(np.uint32)
        samples = np.zeros((rows, roots), dtype=np.int64)
        for start in range(0, len(states), batch_size):
            batch = descriptors[start : start + batch_size]
            # The shared-factor helper tiles its device workspace internally.
            bytes_per_root = 8 * rows
            if not shared_factors:
                bytes_per_root += 4 * len(batch) * workspace
            tile = max(1, (32 << 20) // bytes_per_root)
            for first in range(0, roots, tile):
                count = min(tile, roots - first)
                raw = np.empty((rows, count), dtype=np.int64)
                error = evaluate(
                    p,
                    roots,
                    first,
                    count,
                    components,
                    crossings,
                    rows,
                    workspace,
                    len(batch),
                    batch.ctypes.data,
                    sizes.ctypes.data,
                    table.ctypes.data,
                    raw.ctypes.data,
                )
                if error == b"out of memory":
                    raise CudaUnavailable("Insufficient device memory for CUDA evaluation.")
                if error:
                    raise RuntimeError(
                        "CUDA state evaluation failed: " + error.decode()
                    )
                samples[:, first : first + count] += raw % p
                samples[:, first : first + count] %= p
        raw = samples.reshape(shape[0], -1)
        final = -raw
        final[1:] += raw[:-1]
        residues = inverse_ntt(final.reshape(rows, roots), powers, low, p)
        lifted += modulus * (((residues - lifted) * pow(modulus, -1, p)) % p)
        modulus *= p
        if modulus > 2 * bound:
            break
    else:
        raise CudaUnavailable("Insufficient transform primes for exact reconstruction.")
    lifted[lifted > modulus // 2] -= modulus
    for row, coeffs in enumerate(lifted):
        nonzero = np.flatnonzero(coeffs)
        if nonzero.size:
            x = origin.copy()
            index = row
            for c in reversed(range(components)):
                index, coordinate = divmod(index, shape[c])
                x[c] += coordinate
            result["terms"].append(
                {
                    "x": x,
                    "q_terms": [
                        {"q": low + int(i), "c": str(coeffs[i])} for i in nonzero[::-1]
                    ],
                }
            )
    return result
