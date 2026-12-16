#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('bot', 'worker', 'both')][string]$Component = 'both',
    [switch]$UpdateSettings,
    [string]$FernetKeyPath
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'start-common.ps1')

function Read-Setting {
    param([string]$Prompt, [string]$Default)

    $value = (Read-Host "$Prompt [$Default]").Trim()
    if ($value -eq '') { return $Default }
    return $value
}

function Read-Flag {
    param([string]$Prompt, [bool]$Default)

    $defaultAnswer = if ($Default) { 'y' } else { 'n' }
    switch (Read-Setting "$Prompt (y/n)" $defaultAnswer) {
        'y' { return $true }
        'n' { return $false }
        default { throw 'Enter y or n.' }
    }
}

function Save-NewSecret {
    param([string]$Directory, [string]$Name, [scriptblock]$ReadValue)

    $path = Join-Path $Directory "$Name.xml"
    if (Test-Path -LiteralPath $path) {
        Write-Host "Kept existing $Name."
        return
    }

    $value = & $ReadValue
    if ($value -isnot [Security.SecureString]) {
        throw "The input for $Name must be a protected SecureString."
    }
    try {
        if ($value.Length -eq 0) {
            throw "Supply a value for $Name."
        }
        try {
            Export-Clixml -LiteralPath $path -InputObject $value -NoClobber
        } catch {
            if (Test-Path -LiteralPath $path) {
                Write-Host "Kept existing $Name."
                return
            }
            throw "Could not save protected secret $Name."
        }
        Write-Host "Saved $Name."
    } finally {
        $value.Dispose()
    }
}

function Read-DatabaseUrl {
    param([string]$Role)

    $password = Read-Host "PostgreSQL password for $Role" -AsSecureString
    try {
        if ($password.Length -eq 0) {
            throw "Supply the PostgreSQL password for $Role."
        }
        $encodedPassword = [Uri]::EscapeDataString([Net.NetworkCredential]::new('', $password).Password)
        $url = "postgresql+psycopg://${Role}:${encodedPassword}@${DatabaseHost}:${DatabasePort}/$encodedDatabase"
        return ConvertTo-SecureString -String $url -AsPlainText -Force
    } finally {
        $password.Dispose()
    }
}

function Read-FernetKey {
    $source = $FernetKeyPath
    if ([string]::IsNullOrEmpty($source)) {
        $source = Join-Path $env:LOCALAPPDATA 'eshopi-agent\feature-007-test-key.xml'
        if (-not (Test-Path -LiteralPath $source)) {
            return Read-Host 'Original Feature 007 Fernet key' -AsSecureString
        }
    }
    if ([IO.Path]::GetExtension($source) -ne '.xml') {
        throw 'FernetKeyPath must point to a protected CLIXML file.'
    }
    try {
        return Import-Clixml -LiteralPath $source
    } catch {
        throw 'Cannot import the existing Fernet key. Check the file and Windows account.'
    }
}

$components = if ($Component -eq 'both') { @('bot', 'worker') } else { @($Component.ToLowerInvariant()) }
$directories = @{}
$configured = @{}
$pending = @(
    foreach ($storeComponent in $components) {
        $directory = Get-EshopiLaunchDirectory $storeComponent
        $directories[$storeComponent] = $directory
        if (Test-Path -LiteralPath (Join-Path $directory 'settings.json')) {
            if (-not $UpdateSettings) {
                $configured[$storeComponent] = Read-EshopiLaunchSettings $directory $storeComponent
                Write-Host "Kept existing $storeComponent settings."
                continue
            }
        }
        $storeComponent
    }
)
if ($pending.Count -eq 0) { return }

if ($configured.Count -gt 0) {
    $existing = @($configured.Values)[0]
    $authorizedUserId = $existing.AuthorizedUserId
    $classificationEnabled = $existing.ClassificationEnabled
} else {
    $authorizedUserId = (Read-Host 'Authorized Telegram user ID').Trim()
    $numericId = 0L
    if ($authorizedUserId -notmatch '^[0-9]{1,19}$' -or
        -not [long]::TryParse($authorizedUserId, [ref]$numericId) -or $numericId -le 0) {
        throw 'Enter a positive numeric Telegram user ID.'
    }
    $classificationEnabled = Read-Flag 'Enable AI email classification' $false
}

$profiles = @{}
$needsDatabase = $false
foreach ($storeComponent in $pending) {
    $profile = @{
        AuthorizedUserId = $authorizedUserId
        ClassificationEnabled = $classificationEnabled
    }
    if ($storeComponent -eq 'bot') {
        $profile.LlmEnabled = Read-Flag 'Enable bot OpenAI replies' $true
        $profile.TasksEnabled = $profile.LlmEnabled -and (Read-Flag 'Enable bot task management' $true)
        if ($classificationEnabled -and -not $profile.TasksEnabled) {
            throw 'Bot OpenAI replies and task management are required for classification.'
        }
        if ($profile.LlmEnabled) {
            $profile.Model = (Read-Host 'Bot OpenAI model').Trim()
        }
    } elseif ($classificationEnabled) {
        $profile.Model = (Read-Host 'Worker classification model').Trim()
    }
    if ($profile.ContainsKey('Model') -and $profile.Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._:-]*$') {
        throw "Enter a valid $storeComponent model name."
    }
    $profiles[$storeComponent] = $profile
    if (($storeComponent -eq 'worker' -or $profile.TasksEnabled) -and
        -not (Test-Path -LiteralPath (Join-Path $directories[$storeComponent] 'ESHOPI_DATABASE_URL.xml'))) {
        $needsDatabase = $true
    }
}

if ($needsDatabase) {
    $databaseHost = Read-Setting 'PostgreSQL host' '127.0.0.1'
    $hostType = [Uri]::CheckHostName($databaseHost)
    if ($hostType -eq [UriHostNameType]::Unknown -or $databaseHost -match '\s') {
        throw 'Supply a valid PostgreSQL host name or IP address.'
    }
    if ($hostType -eq [UriHostNameType]::IPv6 -and -not $databaseHost.StartsWith('[')) {
        $databaseHost = "[$databaseHost]"
    }
    $databasePort = 0
    if (-not [int]::TryParse((Read-Setting 'PostgreSQL port' '5433'), [ref]$databasePort) -or
        $databasePort -lt 1 -or $databasePort -gt 65535) {
        throw 'Enter a PostgreSQL port from 1 to 65535.'
    }
    $encodedDatabase = [Uri]::EscapeDataString((Read-Setting 'PostgreSQL database' 'eshopi_agent'))
}

foreach ($storeComponent in $pending) {
    $directory = $directories[$storeComponent]
    $profile = $profiles[$storeComponent]
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
    Write-Host "Setting up the $storeComponent store."

    Save-NewSecret $directory 'TELEGRAM_BOT_TOKEN' {
        Read-Host 'Telegram bot token' -AsSecureString
    }
    if ($storeComponent -eq 'worker' -or $profile.TasksEnabled) {
        Save-NewSecret $directory 'ESHOPI_DATABASE_URL' { Read-DatabaseUrl "eshopi_$storeComponent" }
    }
    if ($storeComponent -eq 'bot') {
        if ($profile.LlmEnabled) {
            Save-NewSecret $directory 'OPENAI_API_KEY' {
                Read-Host 'OpenAI API key for the bot' -AsSecureString
            }
        }
    } else {
        Save-NewSecret $directory 'ESHOPI_CREDENTIAL_KEY' { Read-FernetKey }
        if ($classificationEnabled) {
            Save-NewSecret $directory 'ESHOPI_EMAIL_CLASSIFICATION_API_KEY' {
                Read-Host 'OpenAI API key for worker classification' -AsSecureString
            }
        }
    }
}

foreach ($storeComponent in $pending) {
    $path = Join-Path $directories[$storeComponent] 'settings.json'
    $json = $profiles[$storeComponent] | ConvertTo-Json
    $temporaryPath = Join-Path $directories[$storeComponent] ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($temporaryPath, $json, [Text.UTF8Encoding]::new($false))
        if ($UpdateSettings -and [IO.File]::Exists($path)) {
            [IO.File]::Replace($temporaryPath, $path, [NullString]::Value)
        } else {
            [IO.File]::Move($temporaryPath, $path)
        }
    } finally {
        [IO.File]::Delete($temporaryPath)
    }
    Write-Host "Saved $storeComponent settings."
}
