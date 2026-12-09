"""Finite-field evaluation and integer reconstruction of FK state sums."""
from contextlib import contextmanager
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
    device_transform = getattr(library, "fk_figure_residues", None)
    if device_transform:
        device_transform.restype = ctypes.c_char_p
        device_transform.argtypes = [*evaluate.argtypes, ctypes.c_int, ctypes.c_uint]
    states, low, high, primes = geometry(degree)
    angles = np.array(states, dtype=np.int32)
    n = 1 << (high-low).bit_length()
    lifted = None
    modulus = 1
    for p in primes:
        omega = pow(3, (p-1)//n, p)
        powers = np.array([pow(omega, i, p) for i in range(n)], dtype=np.int64)
        table = powers.astype(np.uint32)
        raw = np.empty((degree, n), dtype=np.uint32 if device_transform else np.int64)
        args = (p, degree, n, len(states), angles.ctypes.data, table.ctypes.data, raw.ctypes.data)
        error = device_transform(*args, low, pow(n, -1, p)) if device_transform else evaluate(*args)
        if error:
            raise RuntimeError("CUDA evaluation failed: " + error.decode())
        raw %= p
        samples = -raw.astype(np.int64, copy=False)
        samples[1:] += raw[:-1]
        residues = samples % p if device_transform else inverse_ntt(samples, powers, low, p)
        lifted = _lift_residues(lifted, residues, modulus, p)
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


def _legacy_state_plan(path):
    """Export the same lattice points, monomials and crossing factors used by OpenMP."""
    with tempfile.TemporaryDirectory(prefix="fk_states_") as folder:
        output = Path(folder) / "states"
        command = [binary_path("fk_main"), str(Path(path).with_suffix("")), str(output)]
        option = "--export-states-binary"
        process = subprocess.run([*command, option], text=True, capture_output=True)
        binary = True
        if process.returncode and f"Unknown option: {option}" in process.stderr:
            binary = False
            process = subprocess.run([*command, "--export-states"], text=True, capture_output=True)
        if process.returncode and "Unknown option: --export-states" in process.stderr:
            raise CudaUnavailable("Rebuild fk_main with CUDA state-export support.")
        if process.returncode:
            raise RuntimeError("FK state enumeration failed: " + process.stderr.strip())
        with output.open("rb") as stream:
            degree, components, crossings = map(int, stream.readline().split())
            width = 2 + components + 6 * crossings
            if binary:
                remaining = output.stat().st_size - stream.tell()
                offsets_count = 1 if remaining == 8 else 1 + components
                count, extra = divmod(remaining - offsets_count * 8, 4 * width)
                if count < 0 or extra:
                    raise ValueError("Incomplete FK state export")
                states = np.fromfile(stream, dtype=np.int32, count=count * width).reshape(count, width)
                offsets = np.fromfile(stream, dtype=np.float64, count=offsets_count).tolist()
            else:
                # Compatibility with executables predating packed export.
                records = []
                for line in stream:
                    if line.startswith(b"offsets "):
                        offsets = list(map(float, line.split()[1:]))
                        break
                    records.append(list(map(int, line.split())))
                else:
                    raise ValueError("Incomplete FK state export")
                states = np.asarray(records, dtype=np.int32).reshape(-1, width)

    q_min = q_max = bound = max_k = kept = 0
    xmin = [degree] * components
    xmax = [-float("inf")] * components
    for row in states:
        normalized = _normalize_state(row.tolist(), degree, components)
        if normalized is None:
            continue
        descriptor, lo, hi, weight, extent, width = normalized
        # All supported root orders divide 2**31. Preserve the residue even
        # if negative-binomial normalization produced a large monomial.
        descriptor[1] %= 1 << 31
        try:
            states[kept] = descriptor
        except OverflowError as exc:
            raise CudaUnavailable("State descriptor exceeds CUDA indexing capacity.") from exc
        kept += 1
        max_k = max(max_k, width)
        q_min, q_max = min(q_min, lo), max(q_max, hi)
        bound += 2 * weight
        for c, x in enumerate(descriptor[2 : 2 + components]):
            xmin[c] = min(xmin[c], x)
            xmax[c] = max(xmax[c], min(degree - 1, x + extent[c] + int(c == 0)))
    states = states[:kept]
    shape = [int(b - a + 1) for a, b in zip(xmin, xmax)] if kept else []
    roots = 1 << (q_max - q_min).bit_length()
    if roots >= 2**31 or any(size >= 2**31 for size in shape):
        raise CudaUnavailable("Requested transform or component grid exceeds CUDA indexing capacity.")
    if kept:
        states[:, 1] %= roots
        states[:, 2 : 2 + components] -= xmin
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


def state_plan(path, folder=None):
    """Prepare normalized descriptors and exact bounds for all transform primes."""
    if folder is None:
        with tempfile.TemporaryDirectory(prefix="fk_states_") as tmp:
            plan = state_plan(path, tmp)
            # Standalone callers own their data after this directory closes.
            try:
                return (*plan[:4], np.array(plan[4]), *plan[5:])
            finally:
                if isinstance(plan[4], np.memmap):
                    plan[4]._mmap.close()
    output = Path(folder) / "plan"
    option = "--export-cuda-plan"
    cmd = [binary_path("fk_main"), str(Path(path).with_suffix("")), str(output), option]
    process = subprocess.run(cmd, text=True, capture_output=True)
    if process.returncode:
        if f"Unknown option: {option}" in process.stderr:
            return _legacy_state_plan(path)
        if "CUDA indexing capacity" in process.stderr:
            raise CudaUnavailable(process.stderr.strip())
        raise RuntimeError("FK state enumeration failed: " + process.stderr.strip())
    summary, minima, maxima, fractional = output.with_suffix(".meta").read_text().splitlines()
    low, high, width, bound = summary.split()
    origin = list(map(int, minima.split()))
    offsets = list(map(float, fractional.split()))
    roots = 1 << (int(high) - int(low)).bit_length()
    with output.open("rb") as stream:
        degree, components, crossings = map(int, stream.readline().split())
        stride = 2 + components + 6 * crossings
        count, extra = divmod(output.stat().st_size - stream.tell(), stride * 4)
        if extra:
            raise ValueError("Incomplete normalized FK state export")
        shape = [b-a+1 for a,b in zip(origin, map(int, maxima.split()))] if count else []
        if roots >= 2**31 or any(n >= 2**31 for n in shape):
            raise CudaUnavailable("Requested transform or component grid exceeds CUDA indexing capacity.")
        if count:
            states = np.memmap(output, dtype=np.int32, mode="r+", offset=stream.tell(),
                               shape=(count, stride))
            for begin in range(0, count, 8192):
                block = states[begin:begin+8192]
                block[:, 1] %= roots
                block[:, 2:2+components] -= origin
        else:
            states = np.empty((0, stride), dtype=np.int32)
    return degree, components, crossings, offsets, states, origin, shape, int(low), roots, int(bound, 16), int(width)


def _lift_residues(lifted, residues, modulus, prime):
    if lifted is None:
        return residues.astype(np.int64, copy=False)
    if modulus * prime > np.iinfo(np.int64).max and lifted.dtype != object:
        lifted = lifted.astype(object)
    # Reduce before multiplying so both intermediates fit on the int64 path.
    delta = (residues - lifted % prime) * pow(modulus, -1, prime) % prime
    lifted += modulus * delta
    return lifted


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


@contextmanager
def _state_evaluator(library):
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
    if hasattr(library, "fk_session_evaluate"):
        create = library.fk_state_session_create
        create.argtypes = []
        create.restype = ctypes.c_void_p
        destroy = library.fk_state_session_destroy
        destroy.argtypes = [ctypes.c_void_p]
        destroy.restype = None
        run = library.fk_session_evaluate
        run.argtypes = [ctypes.c_void_p, ctypes.c_int, *evaluate.argtypes]
        run.restype = ctypes.c_char_p
        session = create()
        if not session:
            raise CudaUnavailable("Insufficient host memory for CUDA evaluation.")
        try:
            yield lambda batch, *args: run(session, batch, *args), 512, session
        finally:
            destroy(session)
    else:
        yield lambda batch, *args: evaluate(*args), 512 if shared_factors else 64, None


_RESIDUE_TILE_BYTES = 32 << 20


def _device_residues(library, session, descriptors, sizes, rows, roots, low,
                     components, crossings, workspace, prime, table):
    run = library.fk_residue_batch
    run.restype = ctypes.c_char_p
    run.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 12 + [ctypes.c_void_p] * 4
    batch_size = 512
    tile_rows = max(1, _RESIDUE_TILE_BYTES // (4 * roots))
    residues = np.empty((rows, roots), dtype=np.uint32)
    scale = pow(roots, -1, prime)
    for first in range(0, rows, tile_rows):
        tile = residues[first:first+tile_rows]
        for start in range(0, len(descriptors), batch_size):
            batch = descriptors[start:start+batch_size]
            error = run(session, start // batch_size, start+len(batch) == len(descriptors),
                        prime, roots, first, len(tile), low, scale, components, crossings,
                        workspace, len(batch), batch.ctypes.data, sizes.ctypes.data,
                        table.ctypes.data, tile.ctypes.data)
            if error == b"out of memory":
                raise CudaUnavailable("Insufficient device memory for CUDA evaluation.")
            if error:
                raise RuntimeError("CUDA state evaluation failed: " + error.decode())
    # Multiplication by x_0 - 1 commutes with the inverse transform.
    raw = residues.reshape(int(sizes[0]), -1)
    final = -raw.astype(np.int64)
    final[1:] += raw[:-1]
    return (final % prime).reshape(rows, roots)


def compute_generic(path, library):
    with tempfile.TemporaryDirectory(prefix="fk_states_") as folder:
        plan = state_plan(path, folder)
        try:
            return _evaluate_plan(plan, library)
        finally:
            if isinstance(plan[4], np.memmap):
                plan[4]._mmap.close()


def _evaluate_plan(plan, library):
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
    ) = plan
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
    if not len(states):
        return result
    rows = prod(shape)
    workspace = sum(shape) + k + 1
    if max(rows, roots, workspace) >= 2**31:
        raise CudaUnavailable(
            "Requested transform or component grid exceeds CUDA indexing capacity."
        )
    descriptors = np.asarray(states, dtype=np.int32)
    sizes = np.array([*shape, *np.cumsum([0, *shape[:-1]])], dtype=np.int32)
    lifted = None
    modulus = 1
    with _state_evaluator(library) as (evaluate, batch_size, session):
        if session and hasattr(library, "fk_prepare_binomials"):
            prepare = library.fk_prepare_binomials
            prepare.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_void_p]
            prepare.restype = ctypes.c_char_p
            error = prepare(session, len(descriptors), components, crossings, roots, descriptors.ctypes.data)
            if error:
                raise CudaUnavailable(error.decode())
        for p, omega in transform_primes(roots):
            powers = np.array([pow(omega, i, p) for i in range(roots)], dtype=np.int64)
            table = powers.astype(np.uint32)
            if session and hasattr(library, "fk_residue_batch"):
                residues = _device_residues(library, session, descriptors, sizes, rows, roots, low,
                                            components, crossings, workspace, p, table)
            else:
                samples = np.zeros((rows, roots), dtype=np.int64)
                for start in range(0, len(states), batch_size):
                    batch = descriptors[start : start + batch_size]
                    # The shared-factor helper tiles its device workspace internally.
                    bytes_per_root = 8 * rows
                    if batch_size == 64:
                        bytes_per_root += 4 * len(batch) * workspace
                    tile = max(1, (32 << 20) // bytes_per_root)
                    for first in range(0, roots, tile):
                        count = min(tile, roots - first)
                        raw = np.empty((rows, count), dtype=np.int64)
                        error = evaluate(
                            start // batch_size,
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
            lifted = _lift_residues(lifted, residues, modulus, p)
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
