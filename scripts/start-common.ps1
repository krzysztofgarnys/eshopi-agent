function Get-EshopiLaunchDirectory {
    param([string]$Component)

    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or
        [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        throw 'Protected launcher storage requires Windows and a local user profile.'
    }
    return Join-Path $env:LOCALAPPDATA "eshopi-agent\launch\$Component"
}

function Read-EshopiLaunchSettings {
    param([string]$Directory, [string]$Component)

    try {
        $config = Get-Content -LiteralPath (Join-Path $Directory 'settings.json') -Raw |
            ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw "Cannot read the $Component settings. Run scripts/setup.ps1 for this component."
    }
    $id = 0L
    if ($config.AuthorizedUserId -isnot [string] -or $config.AuthorizedUserId -notmatch '^[0-9]{1,19}$' -or
        -not [long]::TryParse($config.AuthorizedUserId, [ref]$id) -or $id -le 0 -or
        $config.ClassificationEnabled -isnot [bool]) {
        throw "Invalid $Component settings. Run scripts/setup.ps1 with -UpdateSettings."
    }
    if ($Component -eq 'bot') {
        if ($config.LlmEnabled -isnot [bool] -or $config.TasksEnabled -isnot [bool] -or
            ($config.TasksEnabled -and -not $config.LlmEnabled) -or
            ($config.ClassificationEnabled -and -not $config.TasksEnabled) -or
            ($config.LlmEnabled -and ($config.Model -isnot [string] -or
                $config.Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._:-]*$'))) {
            throw 'Invalid bot feature settings. Run scripts/setup.ps1 with -UpdateSettings.'
        }
    } elseif ($config.ClassificationEnabled -and ($config.Model -isnot [string] -or
        $config.Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._:-]*$')) {
        throw 'Invalid worker model setting. Run scripts/setup.ps1 with -UpdateSettings.'
    }
    return $config
}

function Read-EshopiSecret {
    param([string]$Directory, [string]$Name)

    $path = Join-Path $Directory "$Name.xml"
    try {
        $value = Import-Clixml -LiteralPath $path -ErrorAction Stop
    } catch {
        throw "Cannot load protected secret $Name. Check the file and Windows account."
    }
    if ($value -isnot [Security.SecureString] -or $value.Length -eq 0) {
        throw "Protected secret $Name must contain a nonempty SecureString."
    }
    try {
        $plain = [Net.NetworkCredential]::new('', $value).Password
        if ($plain -match '[\s\x00]') {
            throw "Protected secret $Name contains whitespace or a null character."
        }
        return $plain
    } finally {
        $value.Dispose()
    }
}

function Start-EshopiProcess {
    param(
        [ValidateSet('bot', 'worker')][string]$Component,
        [switch]$ValidateOnly
    )

    $directory = Get-EshopiLaunchDirectory $Component
    $config = Read-EshopiLaunchSettings $directory $Component
    $uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $uv) {
        throw 'Install the repository-pinned uv and put it on PATH.'
    }
    $settings = @{
        TELEGRAM_BOT_TOKEN = Read-EshopiSecret $directory 'TELEGRAM_BOT_TOKEN'
        TELEGRAM_AUTHORIZED_USER_ID = $config.AuthorizedUserId
        ESHOPI_EMAIL_CLASSIFICATION_ENABLED = $config.ClassificationEnabled.ToString().ToLowerInvariant()
    }
    if ($Component -eq 'bot') {
        $settings.ESHOPI_TASKS_ENABLED = $config.TasksEnabled.ToString().ToLowerInvariant()
        $settings.ESHOPI_LLM_ENABLED = $config.LlmEnabled.ToString().ToLowerInvariant()
        if ($config.TasksEnabled) {
            $settings.ESHOPI_DATABASE_URL = Read-EshopiSecret $directory 'ESHOPI_DATABASE_URL'
        }
        if ($config.LlmEnabled) {
            $settings.OPENAI_API_KEY = Read-EshopiSecret $directory 'OPENAI_API_KEY'
            $settings.OPENAI_MODEL = $config.Model
        }
    } else {
        $settings.ESHOPI_DATABASE_URL = Read-EshopiSecret $directory 'ESHOPI_DATABASE_URL'
        $settings.ESHOPI_CREDENTIAL_KEY = Read-EshopiSecret $directory 'ESHOPI_CREDENTIAL_KEY'
        if ($config.ClassificationEnabled) {
            $settings.ESHOPI_EMAIL_CLASSIFICATION_API_KEY = Read-EshopiSecret $directory 'ESHOPI_EMAIL_CLASSIFICATION_API_KEY'
            $settings.ESHOPI_EMAIL_CLASSIFICATION_MODEL = $config.Model
        }
    }

    # Give each child only its own application settings, even from a reused terminal.
    $inheritedNames = [Environment]::GetEnvironmentVariables('Process').Keys |
        Where-Object { $_ -match '^(ESHOPI_|OPENAI_|TELEGRAM_|PG)' }
    $previous = @{}
    Push-Location (Split-Path -Parent $PSScriptRoot)
    try {
        foreach ($name in (@($inheritedNames) + @($settings.Keys) | Sort-Object -Unique)) {
            $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
        foreach ($name in $settings.Keys) {
            [Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
        }

        & $uv.Source run --locked --no-env-file python -I -B scripts/validate-launch.py $Component | Out-Host
        $code = $LASTEXITCODE
        if ($code -ne 0 -or $ValidateOnly) {
            return $code
        }

        & $uv.Source run --locked --no-env-file python -I -m "eshopi_agent.$Component" | Out-Host
        return $LASTEXITCODE
    } finally {
        foreach ($name in $previous.Keys) {
            [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
        }
        Pop-Location
    }
}
