"""Temporary per-run workspaces for the live benchmark command-line tools."""

from contextlib import contextmanager, suppress
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4


@contextmanager
def benchmark_workspace(root: Path, work_dir: Path | None, *, prefix: str):
    if work_dir is None:
        temporary = None
        try:
            temporary = tempfile.TemporaryDirectory(prefix=prefix, ignore_cleanup_errors=True)
            path = Path(temporary.name)
            # A Windows sandbox can create the root but deny creating children in it.
            probe = path / ".workspace_probe"
            probe.mkdir()
            probe.rmdir()
        except PermissionError:
            if temporary is not None:
                # The inaccessible directory may be removable through its parent.
                with suppress(OSError):
                    Path(temporary.name).rmdir()
                with suppress(PermissionError):
                    temporary.cleanup()
        else:
            with temporary:
                yield path
            return

    parent = (work_dir if work_dir is not None else root / "output").resolve()
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / f"_tmp_bench_{uuid4().hex[:12]}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path)
