import subprocess
import sys
from pathlib import Path


def test_installed_package_imports_outside_checkout(tmp_path: Path) -> None:
    assert not tmp_path.resolve().is_relative_to(Path(__file__).resolve().parents[1])
    for package, other in (("bot", "worker"), ("worker", "bot")):
        check_imports = (
            "import sys; from importlib.metadata import version; "
            f"from eshopi_agent.{package}.runtime import main; "
            "version('eshopi-agent'); "
            f"assert 'eshopi_agent.{other}' not in sys.modules; "
            "assert 'yaml' not in sys.modules; "
        )
        if package == "bot":
            check_imports += (
                "assert {'eshopi_agent.persistence.email.accounts', "
                "'eshopi_agent.persistence.email.credentials', "
                "'eshopi_agent.persistence.email.smtp_profiles', "
                "'eshopi_agent.worker.credential_crypto'}.isdisjoint(sys.modules)"
            )
        subprocess.run(
            [sys.executable, "-I", "-c", check_imports],
            cwd=tmp_path,
            check=True,
        )
