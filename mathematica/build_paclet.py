"""Build the distributable paclet from its checked-in sources."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

root = Path(__file__).resolve().parent
with ZipFile(root / "FkCompute.paclet", "w") as archive:
    for name in ("PacletInfo.wl", "Kernel/init.m", "Kernel/FkCompute.wl"):
        path = root / "FkCompute" / name
        entry = ZipInfo(path.relative_to(root).as_posix())
        archive.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED)
