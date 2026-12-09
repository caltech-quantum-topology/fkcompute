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


@pytest.mark.parametrize("braid", [[1, 1, 1], [1, -2]*2, [1, 1], [1, -2]*3])
def test_generic_kernel(tmp_path, braid):
    pytest.importorskip("fkcompute_cuda")
    library = ctypes.CDLL(str(cuda.files("fkcompute_cuda").joinpath("libfk41.so")))
    library.fk_cuda_probe.restype = ctypes.c_char_p
    if library.fk_cuda_probe():
        pytest.skip("CUDA device unavailable")
    cpu = fk(braid, 8, backend="cpu", save_data=True, save_dir=str(tmp_path), name="case")
    gpu = cuda.compute_generic(tmp_path / "case_ilp.csv", library)
    assert gpu["terms"] == cpu["terms"]
    for key in ("num_x_variables", "max_x_degrees", "overall_x_powers", "overall_q_power"):
        assert gpu["metadata"][key] == cpu["metadata"][key]
