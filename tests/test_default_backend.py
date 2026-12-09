import json

import pytest

from fkcompute import fk
from fkcompute.infra import cuda


@pytest.mark.parametrize("available", [True, False])
def test_auto_is_default_for_braids_and_config_jobs(tmp_path, monkeypatch, available):
    calls = []

    def compute_cuda(path, degree):
        calls.append(degree)
        if not available:
            raise cuda.CudaUnavailable("device unavailable")
        return {"terms": [], "metadata": {}}

    monkeypatch.setattr(cuda, "compute_cuda", compute_cuda)
    braid = [1, 1, 1]
    expected = "cuda" if available else "cpu"
    assert fk(braid, 2)["metadata"]["backend"] == expected

    config = tmp_path / "jobs.json"
    job = {"braid": braid, "degree": 2}
    config.write_text(json.dumps({"computations": [
        dict(job, name="default"), dict(job, name="pinned", backend="cpu")
    ]}))
    results = fk(str(config))
    assert results["default"]["metadata"]["backend"] == expected
    assert results["pinned"]["metadata"]["backend"] == "cpu"
    assert calls == [2, 2]
