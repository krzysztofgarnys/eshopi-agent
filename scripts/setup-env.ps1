#Requires -Version 5.1
[CmdletBinding(DefaultParameterSetName = 'Load')]
param(
    [Parameter(ParameterSetName = 'Configure')]
    [Parameter(Mandatory, ParameterSetName = 'Load')]
    [Parameter(Mandatory, ParameterSetName = 'Validate')]
    [Parameter(Mandatory, ParameterSetName = 'Start')]
    [Parameter(Mandatory, ParameterSetName = 'EvalProvider')]
    [ValidateSet('Bot', 'Worker', 'CredentialOperator', 'All')][string]$Role = 'All',
    [Parameter(Mandatory)][ValidateSet('Local', 'E2E')][string]$Environment,
    [Parameter(Mandatory, ParameterSetName = 'Configure')][switch]$Configure,
    [Parameter(ParameterSetName = 'Configure')][string]$FernetKeyPath,
    [Parameter(ParameterSetName = 'Configure')][hashtable]$Settings,
    [Parameter(ParameterSetName = 'Configure')][string]$OpenAIModel,
    [Parameter(ParameterSetName = 'Configure')][string]$TelegramUserId,
    [Parameter(ParameterSetName = 'Configure')][bool]$LlmEnabled,
    [Parameter(ParameterSetName = 'Configure')][bool]$EmailClassificationEnabled,
    [Parameter(ParameterSetName = 'Configure')][bool]$EmailReplyEnabled,
    [Parameter(ParameterSetName = 'Configure')][bool]$ConversationalRepliesEnabled,
    [Parameter(ParameterSetName = 'Configure')][Security.SecureString]$TelegramBotToken,
    [Parameter(ParameterSetName = 'Configure')][Security.SecureString]$DatabasePassword,
    [Parameter(ParameterSetName = 'Configure')][Security.SecureString]$FernetKey,
    [Parameter(ParameterSetName = 'Configure')][Security.SecureString]$OpenAIApiKey,
    [Parameter(Mandatory, ParameterSetName = 'Validate')][switch]$ValidateOnly,
    [Parameter(Mandatory, ParameterSetName = 'Start')][switch]$Start,
    [Parameter(Mandatory, ParameterSetName = 'EvalProvider')][switch]$EvalProviderOnly,
    [Parameter(ParameterSetName = 'Load')]
    [Parameter(ParameterSetName = 'Validate')]
    [Parameter(ParameterSetName = 'Start')][switch]$DisableClassification
)

$ErrorActionPreference = 'Stop'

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
    param([string]$Name, [scriptblock]$ReadValue)

    $path = Join-Path $profileDirectory "$Name.xml"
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
    $password = Read-Host "PostgreSQL password for $databaseRole" -AsSecureString
    try {
        if ($password.Length -eq 0) {
            throw "Supply the PostgreSQL password for $databaseRole."
        }
        $encodedPassword = [Uri]::EscapeDataString([Net.NetworkCredential]::new('', $password).Password)
        $url = "postgresql+psycopg://${databaseRole}:${encodedPassword}@${DatabaseHost}:${DatabasePort}/$encodedDatabase"
        return ConvertTo-SecureString -String $url -AsPlainText -Force
    } finally {
        $password.Dispose()
    }
}

function Read-FernetKey {
    $source = $FernetKeyPath
    if ([string]::IsNullOrEmpty($source)) {
        $source = if ($Environment -eq 'E2E') {
            Join-Path $env:LOCALAPPDATA 'eshopi-e2e-test-key.xml'
        } else {
            Join-Path $env:LOCALAPPDATA 'eshopi-agent\feature-007-test-key.xml'
        }
        if (-not (Test-Path -LiteralPath $source)) {
            return Read-Host 'Existing deployment Fernet key' -AsSecureString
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

function Read-EshopiSecret {
    param([string]$Name, [string]$Source)

    $path = Join-Path $profileDirectory "$Source.xml"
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


function Clear-ApplicationSettings {
    foreach ($name in [System.Environment]::GetEnvironmentVariables('Process').Keys) {
        if ($name -match '^(ESHOPI_|OPENAI_|TELEGRAM_|PG)' -or $name -in @('POSTGRES_DB', 'POSTGRES_USER', 'POSTGRES_PASSWORD')) {
            [System.Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
    }
}

function Read-Profile {
    try {
        $profile = Get-Content -LiteralPath $profilePath -Raw | ConvertFrom-Json
    } catch {
        throw "Cannot read settings.json for $Environment/$Role. Run setup-env.ps1 with -Configure."
    }
    if ($profile -isnot [pscustomobject]) { throw 'Invalid protected settings profile.' }
    return $profile
}

function Assert-Profile {
    param($Profile)
    if ($Role -eq 'CredentialOperator') { return }
    $id = 0L
    if ($Profile.AuthorizedUserId -isnot [string] -or $Profile.AuthorizedUserId -notmatch '^[0-9]{1,19}$' -or
        -not [long]::TryParse($Profile.AuthorizedUserId, [ref]$id) -or $id -le 0) {
        throw 'Missing or invalid TELEGRAM_AUTHORIZED_USER_ID. Run setup-env.ps1 with -Configure.'
    }
    if ($Profile.ClassificationEnabled -isnot [bool]) {
        throw 'Missing or invalid ESHOPI_EMAIL_CLASSIFICATION_ENABLED. Run setup-env.ps1 with -Configure.'
    }
    if ($null -ne $Profile.ReplyGenerationEnabled -and $Profile.ReplyGenerationEnabled -isnot [bool]) {
        throw 'Missing or invalid ESHOPI_EMAIL_REPLY_ENABLED.'
    }
    if ($Role -eq 'Bot') {
        if ($null -ne $Profile.ConversationalRepliesEnabled -and $Profile.ConversationalRepliesEnabled -isnot [bool]) { throw 'Invalid ESHOPI_CONVERSATIONAL_REPLIES_ENABLED.' }
        if ($Profile.ConversationalRepliesEnabled -and -not $Profile.ReplyGenerationEnabled) { throw 'Conversational replies require Feature 010 reply drafting.' }
        if ($Profile.ReplyGenerationEnabled -and -not $Profile.TasksEnabled) { throw 'Bot reply drafting requires task management.' }
        if ($Profile.LlmEnabled -isnot [bool] -or $Profile.TasksEnabled -isnot [bool]) {
            throw 'Missing or invalid ESHOPI_LLM_ENABLED or ESHOPI_TASKS_ENABLED. Run setup-env.ps1 with -Configure.'
        }
        if (($Profile.TasksEnabled -and -not $Profile.LlmEnabled) -or
            ($Profile.ClassificationEnabled -and -not $Profile.TasksEnabled -and -not $DisableClassification)) {
            throw 'Bot tasks require OpenAI, and Bot classification controls require tasks.'
        }
    }
}

function Get-SecretSources {
    param($Profile, [bool]$Classification)
    $sources = @{}
    if ($Role -ne 'CredentialOperator') { $sources.TELEGRAM_BOT_TOKEN = 'TELEGRAM_BOT_TOKEN' }
    if ($Role -ne 'Bot' -or $Profile.TasksEnabled) { $sources.ESHOPI_DATABASE_URL = 'ESHOPI_DATABASE_URL' }
    if ($Role -ne 'Bot') { $sources.ESHOPI_CREDENTIAL_KEY = 'ESHOPI_CREDENTIAL_KEY' }
    if (($Role -eq 'Bot' -and $Profile.LlmEnabled) -or ($Role -eq 'Worker' -and ($Classification -or $Profile.ReplyGenerationEnabled))) {
        $sources.OPENAI_API_KEY = 'OPENAI_API_KEY'
        if ($Role -eq 'Worker' -and -not (Test-Path -LiteralPath (Join-Path $profileDirectory 'OPENAI_API_KEY.xml')) -and
            (Test-Path -LiteralPath (Join-Path $profileDirectory 'ESHOPI_EMAIL_CLASSIFICATION_API_KEY.xml'))) {
            $sources.OPENAI_API_KEY = 'ESHOPI_EMAIL_CLASSIFICATION_API_KEY'
        }
    }
    return $sources
}

function Save-Profile {
    $existing = @{}
    if (Test-Path -LiteralPath $profilePath) { $existing = Read-Profile }
    $profile = @{}
    if ($Role -ne 'CredentialOperator') {
        $profile.AuthorizedUserId = Read-Setting 'Authorized Telegram user ID' $existing.AuthorizedUserId
        $profile.ClassificationEnabled = $false
        if ($Role -eq 'Bot') {
            $profile.LlmEnabled = Read-Flag 'Enable Bot OpenAI' ($existing.LlmEnabled -ne $false)
            $profile.TasksEnabled = $profile.LlmEnabled -and (Read-Flag 'Enable Bot task management' ($existing.TasksEnabled -ne $false))
        }
        if ($Role -eq 'Worker' -or $profile.TasksEnabled) {
            $profile.ClassificationEnabled = Read-Flag 'Enable AI email classification' ($existing.ClassificationEnabled -eq $true)
            $profile.ReplyGenerationEnabled = Read-Flag 'Enable AI email reply drafting' ($existing.ReplyGenerationEnabled -eq $true)
        }
        if ($Role -eq 'Bot') { $profile.ConversationalRepliesEnabled = [bool]($profile.ReplyGenerationEnabled -and $existing.ConversationalRepliesEnabled) }
        if ($profile.LlmEnabled -or ($Role -eq 'Worker' -and ($profile.ClassificationEnabled -or $profile.ReplyGenerationEnabled))) {
            $profile.Model = Read-Setting 'OpenAI Responses model for this role' $existing.Model
            if ($profile.Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._:-]*$') { throw 'Supply a valid OPENAI_MODEL.' }
        }
        Assert-Profile $profile
    }
    New-Item -ItemType Directory -Force -Path $profileDirectory | Out-Null
    $sources = Get-SecretSources $profile ([bool]$profile.ClassificationEnabled)
    if ($sources.ContainsKey('ESHOPI_DATABASE_URL') -and
        -not (Test-Path -LiteralPath (Join-Path $profileDirectory 'ESHOPI_DATABASE_URL.xml'))) {
        $databaseHost = '127.0.0.1'
        $databasePort = 55438
        $databaseName = 'eshopi_e2e'
        if ($Environment -eq 'Local') {
            $databaseHost = Read-Setting 'PostgreSQL host' '127.0.0.1'
            $databaseName = Read-Setting 'PostgreSQL database' 'eshopi_agent'
            if (-not [int]::TryParse((Read-Setting 'PostgreSQL port' '5433'), [ref]$databasePort) -or
                $databasePort -lt 1 -or $databasePort -gt 65535) {
                throw 'Enter a PostgreSQL port from 1 to 65535.'
            }
        }
        $hostType = [Uri]::CheckHostName($databaseHost)
        if ($hostType -eq [UriHostNameType]::Unknown -or $databaseHost -match '\s') {
            throw 'Supply a valid PostgreSQL host name or IP address.'
        }
        if ($hostType -eq [UriHostNameType]::IPv6 -and -not $databaseHost.StartsWith('[')) {
            $databaseHost = "[$databaseHost]"
        }
        $encodedDatabase = [Uri]::EscapeDataString($databaseName)
        Save-NewSecret 'ESHOPI_DATABASE_URL' { Read-DatabaseUrl }
    }
    foreach ($name in ($sources.Keys | Sort-Object)) {
        switch ($name) {
            'TELEGRAM_BOT_TOKEN' { Save-NewSecret $name { Read-Host 'Telegram bot token' -AsSecureString } }
            'ESHOPI_CREDENTIAL_KEY' { Save-NewSecret $name { Read-FernetKey } }
            'OPENAI_API_KEY' { Save-NewSecret $sources[$name] { Read-Host "OpenAI API key for $Role" -AsSecureString } }
        }
    }
    $temporaryPath = Join-Path $profileDirectory ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($temporaryPath, ($profile | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($profilePath)) {
            [IO.File]::Replace($temporaryPath, $profilePath, [NullString]::Value)
        } else {
            [IO.File]::Move($temporaryPath, $profilePath)
        }
    } finally {
        [IO.File]::Delete($temporaryPath)
    }
}

function Get-DefaultDatabaseEndpoint {
    if ($Environment -eq 'E2E') {
        return @{ DatabaseHost = '127.0.0.1'; DatabasePort = 55438; DatabaseName = 'eshopi_e2e' }
    }
    return @{ DatabaseHost = '127.0.0.1'; DatabasePort = 5433; DatabaseName = 'eshopi_agent' }
}

function Read-SavedDatabaseEndpoint {
    $old = Read-EshopiSecret 'ESHOPI_DATABASE_URL' 'ESHOPI_DATABASE_URL'
    if ($old -notmatch '\Apostgresql\+psycopg://([^:@/]+):[^@/]+@(\[[^\]]+\]|[^@:/]+):([0-9]+)/([^/?#]+)\z' -or
        $Matches[1] -cne $databaseRole) {
        throw 'Cannot reuse the saved database endpoint. Check ESHOPI_DATABASE_URL for this role.'
    }
    return @{
        DatabaseHost = $Matches[2]
        DatabasePort = [int]$Matches[3]
        DatabaseName = [Uri]::UnescapeDataString($Matches[4])
    }
}

function Get-DatabaseUpdate {
    param([hashtable]$Values, [Security.SecureString]$Password)

    $endpoint = Get-DefaultDatabaseEndpoint
    if ($Environment -eq 'Local' -and (Test-Path -LiteralPath (Join-Path $profileDirectory 'ESHOPI_DATABASE_URL.xml'))) {
        $endpoint = Read-SavedDatabaseEndpoint
    }
    $hostName = $endpoint.DatabaseHost
    $port = $endpoint.DatabasePort
    $name = $endpoint.DatabaseName
    if ($Values.ContainsKey('DatabaseHost')) { $hostName = $Values.DatabaseHost }
    if ($Values.ContainsKey('DatabasePort')) { $port = $Values.DatabasePort }
    if ($Values.ContainsKey('DatabaseName')) { $name = $Values.DatabaseName }

    $numericPort = 0
    if ($hostName -isnot [string] -or [Uri]::CheckHostName($hostName) -eq [UriHostNameType]::Unknown -or $hostName -match '\s') {
        throw 'Invalid DatabaseHost.'
    }
    if (-not [int]::TryParse([string]$port, [ref]$numericPort) -or $numericPort -lt 1 -or $numericPort -gt 65535) {
        throw 'Invalid DatabasePort.'
    }
    if ($name -isnot [string] -or [string]::IsNullOrWhiteSpace($name) -or $name -match '[\x00-\x1f]') {
        throw 'Invalid DatabaseName.'
    }
    if ($Environment -eq 'E2E' -and ($hostName -cne '127.0.0.1' -or $numericPort -ne 55438 -or $name -cne 'eshopi_e2e')) {
        throw 'The E2E profile must use 127.0.0.1:55438/eshopi_e2e.'
    }
    if ($Environment -eq 'Local' -and $name -eq 'eshopi_e2e') { throw 'Use the E2E profile for eshopi_e2e.' }
    if ([Uri]::CheckHostName($hostName) -eq [UriHostNameType]::IPv6 -and -not $hostName.StartsWith('[')) {
        $hostName = "[$hostName]"
    }
    $encodedPassword = [Uri]::EscapeDataString([Net.NetworkCredential]::new('', $Password).Password)
    $url = 'postgresql+psycopg://{0}:{1}@{2}:{3}/{4}' -f $databaseRole, $encodedPassword, $hostName, $numericPort, [Uri]::EscapeDataString($name)
    return ConvertTo-SecureString $url -AsPlainText -Force
}

function Save-ProtectedUpdate {
    param([hashtable]$Profile, [hashtable]$Secrets, [bool]$WriteProfile)

    $namesToWrite = @($Secrets.Keys | Sort-Object)
    if ($WriteProfile) { $namesToWrite += 'settings.json' }
    if (-not $namesToWrite.Count) { return }
    New-Item -ItemType Directory -Force -Path $profileDirectory | Out-Null
    $writes = @()
    try {
        foreach ($name in $namesToWrite) {
            $file = if ($name -eq 'settings.json') { $name } else { "$name.xml" }
            $write = @{
                Target = Join-Path $profileDirectory $file
                Pending = Join-Path $profileDirectory ([IO.Path]::GetRandomFileName())
                Backup = Join-Path $profileDirectory ([IO.Path]::GetRandomFileName())
                Applied = $false
            }
            $writes += $write
            if ($name -eq 'settings.json') {
                [IO.File]::WriteAllText($write.Pending, ($Profile | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
            } else {
                Export-Clixml -LiteralPath $write.Pending -InputObject $Secrets[$name] -NoClobber
            }
        }
        foreach ($write in $writes) {
            if ([IO.File]::Exists($write.Target)) {
                [IO.File]::Replace($write.Pending, $write.Target, $write.Backup)
            } else {
                [IO.File]::Move($write.Pending, $write.Target)
            }
            $write.Applied = $true
        }
    } catch {
        for ($i = $writes.Count - 1; $i -ge 0; $i--) {
            $write = $writes[$i]
            if (-not $write.Applied) { continue }
            if ([IO.File]::Exists($write.Backup)) {
                [IO.File]::Replace($write.Backup, $write.Target, [NullString]::Value)
            } else {
                [IO.File]::Delete($write.Target)
            }
        }
        throw 'Could not save the protected profile update.'
    } finally {
        foreach ($write in $writes) {
            [IO.File]::Delete($write.Pending)
        }
    }
    foreach ($write in $writes) { [IO.File]::Delete($write.Backup) }
}

function Save-ProfileUpdate {
    param([hashtable]$Options)

    $FernetKeyPath = $Options.FernetKeyPath

    $profile = @{}
    $writeProfile = -not (Test-Path -LiteralPath $profilePath)
    if (-not $writeProfile) {
        foreach ($property in (Read-Profile).PSObject.Properties) {
            $profile[$property.Name] = $property.Value
        }
    } elseif ($Role -ne 'CredentialOperator') {
        $profile.ClassificationEnabled = $false
        if ($Role -eq 'Bot') {
            $profile.LlmEnabled = $false
            $profile.TasksEnabled = $false
        }
    }

    $profileNames = @()
    if ($Role -ne 'CredentialOperator') { $profileNames += @('AuthorizedUserId', 'ClassificationEnabled', 'ReplyGenerationEnabled', 'Model') }
    if ($Role -eq 'Bot') { $profileNames += @('LlmEnabled', 'TasksEnabled', 'ConversationalRepliesEnabled') }
    $values = @{}
    foreach ($name in $Options.Settings.Keys) { $values[$name] = $Options.Settings[$name] }
    $profileParameters = @{
        OpenAIModel = 'Model'
        TelegramUserId = 'AuthorizedUserId'
        LlmEnabled = 'LlmEnabled'
        EmailClassificationEnabled = 'ClassificationEnabled'
        EmailReplyEnabled = 'ReplyGenerationEnabled'
        ConversationalRepliesEnabled = 'ConversationalRepliesEnabled'
    }
    foreach ($parameter in $profileParameters.Keys) {
        if ($Options.ContainsKey($parameter)) { $values[$profileParameters[$parameter]] = $Options[$parameter] }
    }

    $databaseNames = @('DatabaseHost', 'DatabasePort', 'DatabaseName')
    $databaseSettings = @{}
    foreach ($name in $values.Keys) {
        if ($name -in $databaseNames) {
            $databaseSettings[$name] = $values[$name]
        } elseif ($name -in $profileNames) {
            $profile[$name] = $values[$name]
            $writeProfile = $true
        } else {
            throw 'Settings contains a key that is unsupported for this role. Supply secrets through the secure parameters.'
        }
    }
    if ($profile.AuthorizedUserId -is [int] -or $profile.AuthorizedUserId -is [long]) {
        $profile.AuthorizedUserId = [string]$profile.AuthorizedUserId
    }
    Assert-Profile $profile
    $sources = Get-SecretSources $profile ([bool]$profile.ClassificationEnabled)
    if (($sources.ContainsKey('OPENAI_API_KEY') -or $values.ContainsKey('Model')) -and
        ($profile.Model -isnot [string] -or $profile.Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._:-]*$')) {
        throw 'Missing or invalid OPENAI_MODEL.'
    }
    if ($databaseSettings.Count -and -not $Options.ContainsKey('DatabasePassword')) {
        throw 'DatabaseHost, DatabasePort and DatabaseName require DatabasePassword.'
    }
    if ($FernetKeyPath -and ($Role -eq 'Bot' -or $Options.ContainsKey('FernetKey'))) {
        throw 'FernetKeyPath requires a Worker or Credential Operator profile and cannot be combined with FernetKey.'
    }

    $updates = @{}
    $names = @{
        TelegramBotToken = 'TELEGRAM_BOT_TOKEN'
        DatabasePassword = 'ESHOPI_DATABASE_URL'
        FernetKey = 'ESHOPI_CREDENTIAL_KEY'
        OpenAIApiKey = 'OPENAI_API_KEY'
    }
    foreach ($parameter in $names.Keys) {
        if (-not $Options.ContainsKey($parameter)) { continue }
        $name = $names[$parameter]
        if (-not $sources.ContainsKey($name)) {
            if ($parameter -eq 'OpenAIApiKey' -and $Role -eq 'Bot') {
                throw 'OpenAIApiKey requires Bot OpenAI. Pass -LlmEnabled $true or enable it in the Bot profile.'
            }
            if ($parameter -eq 'OpenAIApiKey' -and $Role -eq 'Worker') {
                throw 'OpenAIApiKey requires Worker classification or reply drafting. Enable one in the Worker profile.'
            }
            throw "$parameter is unavailable for this role or its enabled features."
        }
        $value = $Options[$parameter]
        if ($null -eq $value -or $value.Length -eq 0) { throw "$parameter requires a nonempty SecureString." }
        $plain = [Net.NetworkCredential]::new('', $value).Password
        if ($plain -match '\x00' -or ($parameter -ne 'DatabasePassword' -and $plain -match '\s')) { throw "Invalid $parameter." }
        if ($parameter -eq 'TelegramBotToken' -and $plain -cnotmatch '\A[0-9]+:[A-Za-z0-9_-]+\z') { throw 'Invalid TelegramBotToken.' }
        if ($parameter -eq 'FernetKey' -and $plain -cnotmatch '\A[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]=\z') { throw 'Invalid FernetKey.' }
        $updates[$name] = $value
    }

    $owned = @()
    try {
        if ($updates.ContainsKey('ESHOPI_DATABASE_URL')) {
            $url = Get-DatabaseUpdate $databaseSettings $updates.ESHOPI_DATABASE_URL
            $owned += $url
            $updates.ESHOPI_DATABASE_URL = $url
        }
        if ($FernetKeyPath -and -not (Test-Path -LiteralPath (Join-Path $profileDirectory 'ESHOPI_CREDENTIAL_KEY.xml'))) {
            $imported = Read-FernetKey
            if ($imported -isnot [Security.SecureString]) { throw 'Invalid protected Fernet key.' }
            $owned += $imported
            $plain = [Net.NetworkCredential]::new('', $imported).Password
            if ($plain -cnotmatch '\A[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]=\z') { throw 'Invalid protected Fernet key.' }
            $updates.ESHOPI_CREDENTIAL_KEY = $imported
        }
        $missing = @(
            foreach ($name in ($sources.Keys | Sort-Object)) {
                if (-not $updates.ContainsKey($name) -and
                    -not (Test-Path -LiteralPath (Join-Path $profileDirectory "$($sources[$name]).xml") -PathType Leaf)) { $name }
            }
        )
        if ($missing.Count) { throw "Missing required settings: $($missing -join ', ')." }
        Save-ProtectedUpdate $profile $updates $writeProfile
    } finally {
        foreach ($value in $owned) { $value.Dispose() }
    }
}


function Get-SharedSecret {
    param([string]$Name, [string[]]$Components)

    $shared = $null
    foreach ($componentName in $Components) {
        $profileDirectory = Join-Path $profileRoot $componentName
        if (-not (Test-Path -LiteralPath (Join-Path $profileDirectory "$Name.xml"))) { continue }
        $saved = Read-EshopiSecret $Name $Name
        if ($null -ne $shared -and $saved -cne $shared) {
            throw "Existing profiles disagree on $Name. Resolve the mismatch using role-specific configuration."
        }
        $shared = $saved
    }
    if ($null -ne $shared) {
        return ConvertTo-SecureString $shared -AsPlainText -Force
    }
}

function Save-EnvironmentProfiles {
    $profiles = @{}
    $userId = $null
    $classification = $null
    $endpoint = $null
    $defaults = Get-DefaultDatabaseEndpoint
    foreach ($roleName in @('Bot', 'Worker', 'CredentialOperator')) {
        $component = $components[$roleName]
        $profileDirectory = Join-Path $profileRoot $component
        $profilePath = Join-Path $profileDirectory 'settings.json'
        $databaseRole = 'eshopi_' + $component.Replace('-', '_')
        $profile = @{}
        if (Test-Path -LiteralPath $profilePath) {
            foreach ($property in (Read-Profile).PSObject.Properties) {
                $profile[$property.Name] = $property.Value
            }
        }
        $profiles[$roleName] = $profile
        if ($roleName -ne 'CredentialOperator') {
            if ($profile.AuthorizedUserId) {
                if ($userId -and $profile.AuthorizedUserId -cne $userId) {
                    throw 'Bot and Worker Telegram user IDs differ. Resolve the mismatch using role-specific configuration.'
                }
                $userId = $profile.AuthorizedUserId
            }
            if ($profile.ClassificationEnabled -is [bool] -and
                ($roleName -eq 'Worker' -or ($null -eq $classification -and $profile.TasksEnabled))) {
                $classification = $profile.ClassificationEnabled
            }
        }
        if (Test-Path -LiteralPath (Join-Path $profileDirectory 'ESHOPI_DATABASE_URL.xml')) {
            $saved = Read-SavedDatabaseEndpoint
            if ($saved.DatabaseName -ceq 'eshopi_e2e' -and $Environment -eq 'Local') {
                throw 'Use the E2E profile for eshopi_e2e.'
            }
            $expected = if ($Environment -eq 'E2E') { $defaults } else { $endpoint }
            if ($expected -and ($saved.DatabaseHost -ne $expected.DatabaseHost -or
                $saved.DatabasePort -ne $expected.DatabasePort -or $saved.DatabaseName -cne $expected.DatabaseName)) {
                throw 'Saved database endpoints disagree with each other or the selected environment. Check the role profiles.'
            }
            $endpoint = $saved
        }
    }

    $owned = @()
    try {
        $telegram = Get-SharedSecret 'TELEGRAM_BOT_TOKEN' @('bot', 'worker')
        if ($null -eq $telegram) { $telegram = Read-Host 'Shared Bot and Worker Telegram bot token' -AsSecureString }
        $owned += $telegram
        $fernet = Get-SharedSecret 'ESHOPI_CREDENTIAL_KEY' @('worker', 'credential-operator')
        if ($null -eq $fernet) { $fernet = Read-FernetKey }
        if ($fernet -isnot [Security.SecureString]) { throw 'Supply the existing deployment Fernet key as a protected SecureString.' }
        $owned += $fernet
        $plain = [Net.NetworkCredential]::new('', $fernet).Password
        if ($plain -cnotmatch '\A[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]=\z') { throw 'Invalid protected Fernet key.' }
        if (-not $userId) { $userId = Read-Setting 'Shared Bot and Worker authorized Telegram user ID' '' }

        $plans = @{}
        foreach ($Role in @('Bot', 'Worker', 'CredentialOperator')) {
            $component = $components[$Role]
            $profileDirectory = Join-Path $profileRoot $component
            $profilePath = Join-Path $profileDirectory 'settings.json'
            $profile = $profiles[$Role]
            $values = @{}
            if ($Role -ne 'CredentialOperator' -and -not $profile.AuthorizedUserId) {
                $values.AuthorizedUserId = $userId
            }
            if ($Role -eq 'Bot') {
                if (-not $profile.ContainsKey('LlmEnabled')) {
                    $values.LlmEnabled = Read-Flag 'Enable Bot OpenAI' $true
                    $profile.LlmEnabled = $values.LlmEnabled
                }
                if (-not $profile.ContainsKey('TasksEnabled')) {
                    $values.TasksEnabled = $profile.LlmEnabled -and (Read-Flag 'Enable Bot task management' $true)
                    $profile.TasksEnabled = $values.TasksEnabled
                }
            }
            if ($Role -ne 'CredentialOperator' -and -not $profile.ContainsKey('ClassificationEnabled')) {
                if ($Role -eq 'Worker' -or $profile.TasksEnabled) {
                    if ($null -eq $classification) { $classification = Read-Flag 'Enable AI email classification' $false }
                    $values.ClassificationEnabled = $classification
                } else {
                    $values.ClassificationEnabled = $false
                }
            }
            foreach ($name in $values.Keys) { $profile[$name] = $values[$name] }
            Assert-Profile $profile
            $sources = Get-SecretSources $profile ([bool]$profile.ClassificationEnabled)
            if ($sources.ContainsKey('OPENAI_API_KEY') -and -not $profile.Model) {
                $values.Model = Read-Setting "OpenAI Responses model for $Role" ''
            }
            $plan = @{ Settings = $values }
            foreach ($name in ($sources.Keys | Sort-Object)) {
                if (Test-Path -LiteralPath (Join-Path $profileDirectory "$($sources[$name]).xml")) { continue }
                switch ($name) {
                    'TELEGRAM_BOT_TOKEN' { $plan.TelegramBotToken = $telegram }
                    'ESHOPI_CREDENTIAL_KEY' { $plan.FernetKey = $fernet }
                    'OPENAI_API_KEY' {
                        $plan.OpenAIApiKey = Read-Host "OpenAI API key for $Role" -AsSecureString
                        $owned += $plan.OpenAIApiKey
                    }
                    'ESHOPI_DATABASE_URL' {
                        if (-not $endpoint) {
                            $endpoint = $defaults
                            if ($Environment -eq 'Local') {
                                $endpoint = @{
                                    DatabaseHost = Read-Setting 'Shared PostgreSQL host' $defaults.DatabaseHost
                                    DatabasePort = Read-Setting 'Shared PostgreSQL port' $defaults.DatabasePort
                                    DatabaseName = Read-Setting 'Shared PostgreSQL database' $defaults.DatabaseName
                                }
                            }
                        }
                        foreach ($field in $endpoint.Keys) { $values[$field] = $endpoint[$field] }
                        $plan.DatabasePassword = Read-Host "PostgreSQL password for eshopi_$($component.Replace('-', '_'))" -AsSecureString
                        $owned += $plan.DatabasePassword
                    }
                }
            }
            $plans[$Role] = $plan
        }

        foreach ($Role in @('Bot', 'Worker', 'CredentialOperator')) {
            $component = $components[$Role]
            $profileDirectory = Join-Path $profileRoot $component
            $profilePath = Join-Path $profileDirectory 'settings.json'
            $databaseRole = 'eshopi_' + $component.Replace('-', '_')
            Save-ProfileUpdate $plans[$Role]
            Write-Host "Saved protected profile for $Environment/$Role."
        }
    } finally {
        foreach ($value in $owned) {
            if ($value -is [Security.SecureString]) { $value.Dispose() }
        }
    }
}

Clear-ApplicationSettings
if ([System.Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or -not $env:LOCALAPPDATA) {
    throw 'Protected launcher storage requires Windows and a local user profile.'
}
$components = @{ Bot = 'bot'; Worker = 'worker'; CredentialOperator = 'credential-operator' }
$profileRoot = Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch'
if ($Environment -eq 'E2E') { $profileRoot = Join-Path $profileRoot 'e2e' }
$parameters = $PSBoundParameters
$scriptedParameters = @(
    'Settings', 'OpenAIModel', 'TelegramUserId', 'LlmEnabled', 'EmailClassificationEnabled', 'EmailReplyEnabled', 'ConversationalRepliesEnabled',
    'TelegramBotToken', 'DatabasePassword', 'FernetKey', 'OpenAIApiKey'
)
$scripted = $scriptedParameters | Where-Object { $parameters.ContainsKey($_) }
if ($Role -eq 'All') {
    if (-not $Configure -or $scripted) {
        throw 'Use -Role All with -Configure and optional -FernetKeyPath. Use a single role for named updates or startup.'
    }
    Save-EnvironmentProfiles
    return
}

$component = $components[$Role]
$databaseRole = 'eshopi_' + $component.Replace('-', '_')
$profileDirectory = Join-Path $profileRoot $component
$profilePath = Join-Path $profileDirectory 'settings.json'

if ($Configure) {
    if ($scripted) {
        Save-ProfileUpdate $parameters
    } else {
        Save-Profile
    }
    Write-Host "Saved protected profile for $Environment/$Role."
    return
}
if ($Start -and $Role -eq 'CredentialOperator') {
    throw 'Load the Credential Operator environment, then invoke a provisioning command.'
}

$profile = Read-Profile
if ($EvalProviderOnly) {
    if ($Role -ne 'Worker') { throw 'Evaluation provider settings require the Worker profile.' }
    if ($profile.Model -isnot [string] -or $profile.Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$') {
        throw 'Missing or invalid Worker OPENAI_MODEL. Run setup-env.ps1 with -Configure.'
    }
    $sources = Get-SecretSources $profile $true
    $providerKey = Read-EshopiSecret 'OPENAI_API_KEY' $sources.OPENAI_API_KEY
    [System.Environment]::SetEnvironmentVariable('OPENAI_API_KEY', $providerKey, 'Process')
    [System.Environment]::SetEnvironmentVariable('OPENAI_MODEL', $profile.Model, 'Process')
    Write-Host "Loaded protected evaluation provider settings for $Environment."
    return
}
Assert-Profile $profile
$classification = $Role -ne 'CredentialOperator' -and $profile.ClassificationEnabled -and -not $DisableClassification
$sources = Get-SecretSources $profile $classification
$missing = @(
    foreach ($name in ($sources.Keys | Sort-Object)) {
        if (-not (Test-Path -LiteralPath (Join-Path $profileDirectory "$($sources[$name]).xml") -PathType Leaf)) { $name }
    }
    if ($sources.ContainsKey('OPENAI_API_KEY') -and [string]::IsNullOrWhiteSpace($profile.Model)) { 'OPENAI_MODEL' }
)
if ($missing.Count) {
    throw "Missing required settings for $Environment/$($Role): $($missing -join ', '). Run setup-env.ps1 with -Configure."
}
$settings = @{}
foreach ($name in $sources.Keys) { $settings[$name] = Read-EshopiSecret $name $sources[$name] }
if ($Role -ne 'CredentialOperator') {
    $settings.TELEGRAM_AUTHORIZED_USER_ID = $profile.AuthorizedUserId
    $settings.ESHOPI_EMAIL_CLASSIFICATION_ENABLED = $classification.ToString().ToLowerInvariant()
    $settings.ESHOPI_EMAIL_REPLY_ENABLED = ([bool]$profile.ReplyGenerationEnabled).ToString().ToLowerInvariant()
}
if ($Role -eq 'Bot') {
    $settings.ESHOPI_CONVERSATIONAL_REPLIES_ENABLED = ([bool]$profile.ConversationalRepliesEnabled).ToString().ToLowerInvariant()
    $settings.ESHOPI_TASKS_ENABLED = $profile.TasksEnabled.ToString().ToLowerInvariant()
    $settings.ESHOPI_LLM_ENABLED = $profile.LlmEnabled.ToString().ToLowerInvariant()
}
if ($sources.ContainsKey('OPENAI_API_KEY')) { $settings.OPENAI_MODEL = $profile.Model }
$uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $uv) { throw 'Install the repository-pinned uv and put it on PATH.' }

$keepSettings = $false
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    foreach ($name in $settings.Keys) {
        [System.Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
    }
    & $uv.Source run --locked --no-env-file python -I -B scripts/validate-launch.py $component ($Environment.ToLowerInvariant())
    if ($LASTEXITCODE -ne 0) { throw "Preflight failed for $Environment/$Role." }
    if ($Start) {
        & $uv.Source run --locked --no-env-file python -I -m "eshopi_agent.$component"
        if ($LASTEXITCODE -ne 0) { throw "$Role exited with status $LASTEXITCODE." }
    } elseif (-not $ValidateOnly) {
        $keepSettings = $true
        Write-Host "Loaded validated settings for $Environment/$Role."
    }
} finally {
    if (-not $keepSettings) { Clear-ApplicationSettings }
    Pop-Location
}
