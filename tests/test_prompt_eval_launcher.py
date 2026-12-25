import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(
    sys.platform != "win32", reason="Protected profiles use Windows DPAPI"
)
@pytest.mark.parametrize(
    "filename", ["OPENAI_API_KEY", "ESHOPI_EMAIL_CLASSIFICATION_API_KEY"]
)
def test_eval_provider_loads_only_existing_provider_settings(
    tmp_path: Path, filename: str
) -> None:
    env = dict(os.environ, LOCALAPPDATA=str(tmp_path), TEST_PROFILE_KEY_NAME=filename)
    script = r"""
        $ErrorActionPreference = 'Stop'
        $path = Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch\e2e\worker'
        New-Item -ItemType Directory -Force $path | Out-Null
        '{"Model":"synthetic-model"}' | Set-Content (Join-Path $path 'settings.json')
        $testValue = 'synthetic-provider-setting'
        ConvertTo-SecureString $testValue -AsPlainText -Force |
            Export-Clixml -LiteralPath (Join-Path $path "$env:TEST_PROFILE_KEY_NAME.xml")
        $env:TELEGRAM_BOT_TOKEN = 'stale'
        $env:ESHOPI_DATABASE_URL = 'stale'
        $env:ESHOPI_CREDENTIAL_KEY = 'stale'
        .\scripts\setup-env.ps1 -Role Worker -Environment E2E -EvalProviderOnly
        if ($env:OPENAI_MODEL -ne 'synthetic-model' -or $env:OPENAI_API_KEY -ne $testValue -or
            $env:TELEGRAM_BOT_TOKEN -or $env:ESHOPI_DATABASE_URL -or $env:ESHOPI_CREDENTIAL_KEY) {
            exit 1
        }
    """
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        capture_output=True,
        timeout=20,
    )
    assert completed.returncode == 0, completed.stderr.decode(errors="replace")
    assert b"synthetic-provider-setting" not in completed.stdout + completed.stderr
