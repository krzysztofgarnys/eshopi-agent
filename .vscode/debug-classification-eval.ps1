# Forward debugpy's launch arguments after resolving the active E2E evaluation inputs.
$ErrorActionPreference = 'Stop'
$pythonArguments = $args
Set-Location (Split-Path -Parent $PSScriptRoot)

try {
    & ./scripts/setup-env.ps1 -Role Worker -Environment E2E -EvalProviderOnly

    $secret = Read-Host 'E2E PostgreSQL administrator password' -AsSecureString
    try {
        if ($secret.Length -eq 0) { throw 'Enter the existing E2E database administrator password.' }
        $password = [Uri]::EscapeDataString([Net.NetworkCredential]::new('', $secret).Password)
        $env:ESHOPI_DATABASE_URL = "postgresql+psycopg://eshopi_e2e_admin:${password}@127.0.0.1:55438/eshopi_e2e"
    } finally {
        $secret.Dispose()
        Remove-Variable password -ErrorAction SilentlyContinue
    }

    $inventoryJson = & uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops list --capability classification
    if ($LASTEXITCODE -ne 0) { throw 'Could not list E2E classification prompts and datasets.' }
    $inventory = ($inventoryJson -join "`n") | ConvertFrom-Json
    $version = $inventory.active_version
    $dataset = @($inventory.datasets)[0]
    if ($version -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$' -or
        $dataset -notmatch '^sha256:[0-9a-f]{64}$') {
        throw 'No active classification prompt or packaged dataset is available.'
    }

    & uv run --locked --no-env-file python -I -u @pythonArguments --version $version --dataset $dataset
    exit $LASTEXITCODE
} finally {
    Remove-Item Env:ESHOPI_DATABASE_URL, Env:OPENAI_API_KEY, Env:OPENAI_MODEL -ErrorAction SilentlyContinue
}
