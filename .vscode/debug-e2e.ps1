# Debugpy passes its Python arguments after the role.
param([ValidateSet('Bot', 'Worker')][string]$Role)

$ErrorActionPreference = 'Stop'
$pythonArguments = $args
Set-Location (Split-Path -Parent $PSScriptRoot)

& ./scripts/setup-env.ps1 -Role $Role -Environment E2E
& uv run --locked --no-env-file python -I -u @pythonArguments
exit $LASTEXITCODE
