import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest


def test_paclet_matches_source():
    root = Path(__file__).resolve().parents[1] / "mathematica"
    sources = {p.relative_to(root).as_posix(): p.read_bytes()
               for p in (root / "FkCompute").rglob("*") if p.is_file()}
    with ZipFile(root / "FkCompute.paclet") as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == sources


@pytest.mark.parametrize("mode", ["compute", "config"])
def test_bridge_stdout_is_one_json_response(mode):
    # A real subprocess writes to fd 1 as the verbose C++ backend does.
    script = """
import subprocess
import sys
from fkcompute import mathematica_bridge as bridge

def verbose_result(request):
    print("Python progress")
    subprocess.run([sys.executable, "-c", "print('native progress')"], check=True)
    return {"terms": []}

bridge._handle_compute = bridge._handle_config = verbose_result
bridge.main()
"""
    result = subprocess.run([sys.executable, "-c", script], text=True,
                            input=json.dumps({"mode": mode}), capture_output=True, check=True)
    assert json.loads(result.stdout) == {"ok": True, "result": {"terms": []}}
    assert "native progress" in result.stderr and "Python progress" in result.stderr


@pytest.mark.parametrize("mode", ["inversion", "inversions"])
def test_inversion_request_is_independent_of_degree(mode):
    from fkcompute.mathematica_bridge import _handle_inversion

    request = {"mode": mode, "braid": [1, 1]}
    result = _handle_inversion(request)
    data = result if mode == "inversions" else [result]
    assert len(data) == (2 if mode == "inversions" else 1)
    assert all("degree" not in datum for datum in data)
    assert _handle_inversion({**request, "degree": 0}) == result


def test_backend_config_override(tmp_path, monkeypatch):
    from fkcompute.infra import cuda

    def unavailable(*args):
        raise cuda.CudaUnavailable("missing CUDA helper")

    monkeypatch.setattr(cuda, "compute_cuda", unavailable)
    from fkcompute.mathematica_bridge import _handle_config

    job = {"braid": [1, 1, 1], "degree": 2, "backend": "cuda"}
    path = tmp_path / "config.json"
    request = {"config": str(path)}
    path.write_text(json.dumps(job))
    with pytest.raises(RuntimeError, match="missing CUDA helper"):
        _handle_config(request)
    assert _handle_config({**request, "backend": "auto"})["metadata"]["backend"] == "cpu"
    path.write_text(json.dumps({"computations": [dict(job, name="a"), dict(job, name="b")]}))
    result = _handle_config({**request, "backend": "cpu"})
    assert [result[k]["metadata"]["backend"] for k in ("a", "b")] == ["cpu", "cpu"]


def test_prepared_cuda_input(tmp_path):
    from fkcompute.infra.cuda import supports_figure_eight

    path = Path(__file__).resolve().parents[1] / "data/4_1_ilp.csv"
    assert supports_figure_eight(path, 11)
    assert not supports_figure_eight(path, 10)
    altered = tmp_path / "altered.csv"
    altered.write_text(path.read_text().replace("/\n/", "/\n-1,1,0,\n/"))
    assert not supports_figure_eight(altered, 11)
