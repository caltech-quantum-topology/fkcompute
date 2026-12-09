import ctypes

import pytest

from fkcompute import fk
from fkcompute.infra import cuda


def test_extra_transform_primes():
    from itertools import islice
    pairs = list(islice(cuda.transform_primes(128), 7))
    assert len({p for p, _ in pairs}) == 7
    for prime, root in pairs:
        assert pow(root, 128, prime) == 1
        assert pow(root, 64, prime) == prime-1


@pytest.fixture
def cuda_library():
    pytest.importorskip("fkcompute_cuda")
    library = ctypes.CDLL(str(cuda.files("fkcompute_cuda").joinpath("libfk41.so")))
    library.fk_cuda_probe.restype = ctypes.c_char_p
    if library.fk_cuda_probe():
        pytest.skip("CUDA device unavailable")
    return library


@pytest.mark.parametrize("braid", [[1, 1, 1], [1, -2]*2, [1, 1], [1, -2]*3])
def test_generic_kernel(tmp_path, braid, cuda_library):
    cpu = fk(braid, 8, backend="cpu", save_data=True, save_dir=str(tmp_path), name="case")
    gpu = cuda.compute_generic(tmp_path / "case_ilp.csv", cuda_library)
    assert gpu["terms"] == cpu["terms"]
    for key in ("num_x_variables", "max_x_degrees", "overall_x_powers", "overall_q_power"):
        assert gpu["metadata"][key] == cpu["metadata"][key]

@pytest.mark.parametrize("pivot", [0, 1])
def test_shared_factor_cancellation(cuda_library, monkeypatch, pivot):
    if not hasattr(cuda_library, "fk_shared_states_host"):
        pytest.skip("CUDA helper predates shared-factor evaluation")
    other = 1 - pivot
    # The first three leaves sum to (1 - q²x) - 1 + q²x before
    # multiplication by the shared 1/(1-qx). They also share (1-y).
    inverse = [pivot, 0, 0, 1, 1, 1]
    finite = [pivot, 0, 0, 1, 2, 0]
    spectator = [other, 0, 0, 1, 0, 0]
    unit = [pivot, 0, 0, 0, 0, 0]
    shifts = [0, 0]
    shifts[pivot] = 1
    y = [0, 0]
    y[other] = 1
    states = [
        [1, 0, 0, 0, *finite, *spectator, *inverse],
        [-1, 0, 0, 0, *spectator, *inverse, *unit],
        [1, 2, *shifts, *inverse, *unit, *spectator],
        [1, 0, *y, *unit, *unit, other, 2, 1, 1, 1, 0],
    ]
    shape = [3, 3]
    shape[pivot] = 6
    # Exercise two CRT primes and the nonzero spectator shift.
    plan = (6, 2, 3, [0, 0, 0], states, [0, 0], shape, 0, 16, cuda.PRIMES[0], 1)
    monkeypatch.setattr(cuda, "state_plan", lambda _: plan)
    result = cuda.compute_generic(None, cuda_library)
    actual = {(tuple(t["x"]), v["q"]): int(v["c"])
              for t in result["terms"] for v in t["q_terms"]}
    # Surviving leaf y(1+q)(1-qy), times the final factor (x_0-1).
    expected = {}
    for power, q_shift, sign in [(1, 0, 1), (2, 1, -1)]:
        for q in [q_shift, q_shift + 1]:
            for offset, coeff in [(0, -sign), (1, sign)]:
                x = [0, 0]
                x[other] = power
                x[0] += offset
                if x[0] < shape[0]:
                    key = tuple(x), q
                    expected[key] = expected.get(key, 0) + coeff
    assert actual == {k: v for k, v in expected.items() if v}
