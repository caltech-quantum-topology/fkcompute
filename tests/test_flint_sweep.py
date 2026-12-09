import pytest

from fkcompute import fk


@pytest.mark.parametrize("threads", [1, 4])
def test_merged_q_rows_keep_their_laurent_offset(threads):
    # For 7_7 the low q powers cancel as partial states are combined.
    braid = [-1, 2, -1, 2, -3, 2, -3]
    result = fk(braid, 8, threads=threads, backend="cpu",
                inversion={"braid": braid, "inversion_data": {0: [1, -1] * 7}})
    row = next(term for term in result["terms"] if term["x"] == [4])
    assert {v["q"]: int(v["c"]) for v in row["q_terms"]} == {
        -2: -4, -1: -8, 0: -20, 1: 4, 2: 4,
    }
    assert result["metadata"]["overall_x_powers"] == [0.5]


def test_borromean_component_cutoffs():
    result = fk([1, -2] * 3, 4, backend="cpu")
    assert result["metadata"]["overall_x_powers"] == [0.5] * 3
    assert all(max(term["x"]) <= 3 for term in result["terms"])
    row = next(term for term in result["terms"] if term["x"] == [3, 3, 3])
    coefficients = {v["q"]: int(v["c"]) for v in row["q_terms"]}
    assert coefficients[0] == -79
    assert coefficients[15] == coefficients[-15] == 1
