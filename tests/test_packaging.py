import subprocess
import sys
from pathlib import Path


def test_installed_package_imports_outside_checkout(tmp_path: Path) -> None:
    assert not tmp_path.resolve().is_relative_to(Path(__file__).resolve().parents[1])
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "from importlib.metadata import version; "
            "from eshopi_agent.worker.runtime import main; version('eshopi-agent')",
        ],
        cwd=tmp_path,
        check=True,
    )
