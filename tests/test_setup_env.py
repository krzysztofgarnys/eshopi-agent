import os
import shutil
import subprocess
from pathlib import Path

import pytest

POWERSHELL = shutil.which("powershell.exe")
SETUP = Path(__file__).resolve().parents[1] / "scripts" / "setup-env.ps1"


pytestmark = pytest.mark.skipif(POWERSHELL is None, reason="Windows DPAPI launcher")


def exercise_setup(tmp_path: Path, script: str) -> str:
    assert POWERSHELL is not None
    uv = tmp_path / "uv.cmd"
    uv.write_text(
        '@echo off\nif "%ESHOPI_FAIL_PREFLIGHT%"=="yes" exit /b 9\n'
        "echo fixture-uv %*\n",
        encoding="ascii",
    )
    fixture = tmp_path / "exercise.ps1"
    fixture.write_text(script, encoding="utf-8")
    result = subprocess.run(
        [
            POWERSHELL,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(fixture),
        ],
        env={
            **os.environ,
            "FIXTURE_PROFILE_ROOT": str(tmp_path),
            "FIXTURE_SETUP": str(SETUP),
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_role_and_environment_switches_clear_stale_settings(tmp_path: Path) -> None:
    output = exercise_setup(
        tmp_path,
        r"""
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = $env:FIXTURE_PROFILE_ROOT
$env:PATH = "$env:FIXTURE_PROFILE_ROOT;$env:PATH"

function New-TestProfile($Relative, $Profile, $Secrets) {
    $directory = Join-Path $env:LOCALAPPDATA "eshopi-agent\launch\$Relative"
    New-Item -ItemType Directory -Force $directory | Out-Null
    $Profile | ConvertTo-Json | Set-Content (Join-Path $directory 'settings.json')
    foreach ($name in $Secrets.Keys) {
        $secure = ConvertTo-SecureString $Secrets[$name] -AsPlainText -Force
        try {
            Export-Clixml -LiteralPath (Join-Path $directory "$name.xml") -InputObject $secure
        } finally { $secure.Dispose() }
    }
}

function Assert-Setting($Name, $Expected) {
    if ([Environment]::GetEnvironmentVariable($Name, 'Process') -ne $Expected) {
        throw "Unexpected environment setting $Name"
    }
}

New-TestProfile 'worker' @{AuthorizedUserId='42'; ClassificationEnabled=$true; Model='worker-model'} @{
    TELEGRAM_BOT_TOKEN='worker-fixture'; ESHOPI_CREDENTIAL_KEY='fernet-fixture';
    ESHOPI_DATABASE_URL='worker-db-fixture'; ESHOPI_EMAIL_CLASSIFICATION_API_KEY='worker-key-fixture'
}
New-TestProfile 'e2e\bot' @{AuthorizedUserId='42'; TasksEnabled=$true; LlmEnabled=$true; ClassificationEnabled=$true; Model='bot-model'} @{
    TELEGRAM_BOT_TOKEN='bot-fixture'; ESHOPI_DATABASE_URL='bot-db-fixture'; OPENAI_API_KEY='bot-key-fixture'
}
New-TestProfile 'e2e\credential-operator' @{} @{
    ESHOPI_DATABASE_URL='operator-db-fixture'; ESHOPI_CREDENTIAL_KEY='operator-fernet-fixture'
}
$env:OPENAI_BASE_URL = 'stale-fixture'
$env:PGPASSWORD = 'stale-fixture'
$env:POSTGRES_PASSWORD = 'stale-fixture'
& $env:FIXTURE_SETUP -Role Worker -Environment Local
Assert-Setting OPENAI_API_KEY 'worker-key-fixture'
Assert-Setting OPENAI_MODEL 'worker-model'
Assert-Setting ESHOPI_DATABASE_URL 'worker-db-fixture'
Assert-Setting ESHOPI_EMAIL_CLASSIFICATION_API_KEY $null
Assert-Setting ESHOPI_EMAIL_REPLY_ENABLED 'false'
Assert-Setting OPENAI_BASE_URL $null
Assert-Setting PGPASSWORD $null
Assert-Setting POSTGRES_PASSWORD $null

& $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -EmailClassificationEnabled $false -EmailReplyEnabled $true
& $env:FIXTURE_SETUP -Role Worker -Environment Local
Assert-Setting ESHOPI_EMAIL_CLASSIFICATION_ENABLED 'false'
Assert-Setting ESHOPI_EMAIL_REPLY_ENABLED 'true'
Assert-Setting OPENAI_API_KEY 'worker-key-fixture'
Assert-Setting OPENAI_MODEL 'worker-model'

& $env:FIXTURE_SETUP -Role Bot -Environment E2E -DisableClassification
Assert-Setting ESHOPI_EMAIL_CLASSIFICATION_ENABLED 'false'
Assert-Setting ESHOPI_CREDENTIAL_KEY $null
Assert-Setting OPENAI_API_KEY 'bot-key-fixture'
Assert-Setting ESHOPI_DATABASE_URL 'bot-db-fixture'
Assert-Setting ESHOPI_CONVERSATIONAL_REPLIES_ENABLED 'false'

& $env:FIXTURE_SETUP -Role Bot -Environment E2E -Configure -EmailReplyEnabled $true -ConversationalRepliesEnabled $true
& $env:FIXTURE_SETUP -Role Bot -Environment E2E
Assert-Setting ESHOPI_EMAIL_REPLY_ENABLED 'true'
Assert-Setting ESHOPI_CONVERSATIONAL_REPLIES_ENABLED 'true'
Assert-Setting OPENAI_API_KEY 'bot-key-fixture'
Assert-Setting ESHOPI_CREDENTIAL_KEY $null

& $env:FIXTURE_SETUP -Role CredentialOperator -Environment E2E
Assert-Setting ESHOPI_CONVERSATIONAL_REPLIES_ENABLED $null
Assert-Setting TELEGRAM_BOT_TOKEN $null
Assert-Setting ESHOPI_EMAIL_REPLY_ENABLED $null
Assert-Setting OPENAI_API_KEY $null
Assert-Setting OPENAI_MODEL $null
Assert-Setting ESHOPI_CREDENTIAL_KEY 'operator-fernet-fixture'
Assert-Setting ESHOPI_DATABASE_URL 'operator-db-fixture'

& $env:FIXTURE_SETUP -Role CredentialOperator -Environment E2E -Configure
Assert-Setting ESHOPI_DATABASE_URL $null

& $env:FIXTURE_SETUP -Role Worker -Environment Local -DisableClassification -ValidateOnly
Assert-Setting OPENAI_API_KEY $null
Assert-Setting ESHOPI_DATABASE_URL $null

& $env:FIXTURE_SETUP -Role Worker -Environment Local -DisableClassification -Start
Assert-Setting ESHOPI_CREDENTIAL_KEY $null

try {
    & $env:FIXTURE_SETUP -Role Worker -Environment E2E
    throw 'Environment fallback unexpectedly worked.'
} catch {
    if ($_.Exception.Message -notmatch 'Cannot read settings.json') { throw }
}

New-TestProfile 'e2e\worker' @{AuthorizedUserId='42'; ClassificationEnabled=$true} @{}
try {
    & $env:FIXTURE_SETUP -Role Worker -Environment E2E
    throw 'Missing settings check unexpectedly passed.'
} catch {
    foreach ($name in @('TELEGRAM_BOT_TOKEN','OPENAI_API_KEY','OPENAI_MODEL','ESHOPI_DATABASE_URL','ESHOPI_CREDENTIAL_KEY')) {
        if ($_.Exception.Message -notmatch $name) { throw }
    }
}
Assert-Setting TELEGRAM_BOT_TOKEN $null

function Read-Host {
    param([string]$Prompt, [switch]$AsSecureString)
    if ($AsSecureString -and $Prompt -eq 'Telegram bot token') {
        return ConvertTo-SecureString 'new-bot-token-fixture' -AsPlainText -Force
    }
    if ($Prompt -like 'Authorized Telegram user ID*') { return '42' }
    if ($Prompt -like 'Enable Bot OpenAI*') { return 'n' }
    throw "Unexpected setup prompt: $Prompt"
}
& $env:FIXTURE_SETUP -Role Bot -Environment Local -Configure
& $env:FIXTURE_SETUP -Role Bot -Environment Local
Assert-Setting TELEGRAM_BOT_TOKEN 'new-bot-token-fixture'
Assert-Setting OPENAI_API_KEY $null
Assert-Setting ESHOPI_CREDENTIAL_KEY $null
""",
    )
    assert "scripts/validate-launch.py worker local" in output
    assert "scripts/validate-launch.py credential-operator e2e" in output
    assert "python -I -m eshopi_agent.worker" in output
    assert "worker-key-fixture" not in output
    assert "operator-fernet-fixture" not in output


def test_scripted_setup_updates_only_explicit_settings_and_secrets(
    tmp_path: Path,
) -> None:
    output = exercise_setup(
        tmp_path,
        r"""
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = $env:FIXTURE_PROFILE_ROOT
$env:PATH = "$env:FIXTURE_PROFILE_ROOT;$env:PATH"
function Read-Host { throw 'Scripted configuration must not prompt.' }
function Protect($Value) {
    ConvertTo-SecureString $Value -AsPlainText -Force
}
function Require($Condition, $Message) {
    if (-not $Condition) { throw $Message }
}

$telegram = Protect '123:synthetic_worker_token'
$password = Protect 'initial:worker@fixture'
$fernet = Protect (('A' * 43) + '=')
$openai = Protect 'initial-worker-api-fixture'
$initial = @{
    AuthorizedUserId = 42; ClassificationEnabled = $true; Model = 'initial-model'
    DatabaseHost = 'localhost'; DatabasePort = 5581; DatabaseName = 'local_worker'
}
& $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -Settings $initial -TelegramBotToken $telegram -DatabasePassword $password -FernetKey $fernet -OpenAIApiKey $openai
Require ($telegram.Length -gt 0 -and $password.Length -gt 0 -and $fernet.Length -gt 0 -and $openai.Length -gt 0) 'Caller secrets were disposed.'

$directory = Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch\worker'
$profilePath = Join-Path $directory 'settings.json'
$openaiPath = Join-Path $directory 'OPENAI_API_KEY.xml'
$databasePath = Join-Path $directory 'ESHOPI_DATABASE_URL.xml'
$oldApiHash = (Get-FileHash $openaiPath).Hash
$oldDatabaseHash = (Get-FileHash $databasePath).Hash
$oldKeyHash = (Get-FileHash (Join-Path $directory 'ESHOPI_CREDENTIAL_KEY.xml')).Hash
$oldTelegramHash = (Get-FileHash (Join-Path $directory 'TELEGRAM_BOT_TOKEN.xml')).Hash

& $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -Settings @{Model='updated-model'}
$profile = Get-Content -Raw $profilePath | ConvertFrom-Json
Require ($profile.AuthorizedUserId -ceq '42' -and $profile.ClassificationEnabled -and $profile.Model -ceq 'updated-model') 'Omitted profile values changed.'
Require ((Get-FileHash $openaiPath).Hash -eq $oldApiHash -and (Get-FileHash $databasePath).Hash -eq $oldDatabaseHash) 'Omitted protected settings changed.'

$replacement = Protect 'replacement-worker-api-fixture'
& $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -OpenAIApiKey $replacement
Require ((Get-FileHash $openaiPath).Hash -ne $oldApiHash) 'Explicit API key update was ignored.'
Require ((Get-FileHash $databasePath).Hash -eq $oldDatabaseHash) 'Database credential changed during API key update.'
$stored = Import-Clixml -LiteralPath $openaiPath
Require ($stored -is [Security.SecureString]) 'API key was stored in an unprotected format.'
$stored.Dispose()

& $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -DatabasePassword (Protect 'new:worker@fixture')
& $env:FIXTURE_SETUP -Role Worker -Environment Local
$database = [uri]$env:ESHOPI_DATABASE_URL
Require ($database.Host -eq 'localhost' -and $database.Port -eq 5581 -and $database.AbsolutePath -eq '/local_worker') 'Omitted database endpoint changed.'
Require ($database.UserInfo -eq 'eshopi_worker:new%3Aworker%40fixture') 'Database role or password encoding changed.'
Require ($env:OPENAI_API_KEY -ceq 'replacement-worker-api-fixture') 'Changed protected API key was not loaded.'
Require ($env:OPENAI_MODEL -ceq 'updated-model') 'Secret-only updates changed the model.'

& $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -OpenAIModel 'named-worker-model'
$mixed = @{Model='hashtable-model'; AuthorizedUserId='999'}
& $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -Settings $mixed -OpenAIModel 'named-worker-model' -TelegramUserId 43
$profile = Get-Content -Raw $profilePath | ConvertFrom-Json
Require ($profile.Model -ceq 'named-worker-model' -and $profile.AuthorizedUserId -ceq '43' -and $profile.ClassificationEnabled) 'Named settings did not take precedence.'
Require ($mixed.Model -ceq 'hashtable-model' -and $mixed.AuthorizedUserId -ceq '999') 'The caller settings hashtable changed.'

$profileHash = (Get-FileHash $profilePath).Hash
$apiHash = (Get-FileHash $openaiPath).Hash
try {
    & $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -TelegramUserId 0
    throw 'Worker accepted an invalid named Telegram user ID.'
} catch {
    if ($_.Exception.Message -notmatch 'TELEGRAM_AUTHORIZED_USER_ID') { throw }
}
try {
    & $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -Settings @{TasksEnabled=$true} -OpenAIApiKey $openai
    throw 'Worker accepted a Bot-only setting.'
} catch {
    if ($_.Exception.Message -notmatch 'unsupported for this role') { throw }
}
try {
    & $env:FIXTURE_SETUP -Role Worker -Environment Local -Configure -Settings @{DatabasePort=5582}
    throw 'Database update omitted the explicit password.'
} catch {
    if ($_.Exception.Message -notmatch 'require DatabasePassword') { throw }
}
Require ((Get-FileHash $profilePath).Hash -eq $profileHash -and (Get-FileHash $openaiPath).Hash -eq $apiHash) 'Invalid update changed stored data.'
Require ((Get-FileHash (Join-Path $directory 'ESHOPI_CREDENTIAL_KEY.xml')).Hash -eq $oldKeyHash) 'Omitted Fernet key changed.'
Require ((Get-FileHash (Join-Path $directory 'TELEGRAM_BOT_TOKEN.xml')).Hash -eq $oldTelegramHash) 'Omitted Telegram token changed.'

try {
    & $env:FIXTURE_SETUP -Role CredentialOperator -Environment E2E -Configure -Settings @{DatabaseName='local_worker'} -DatabasePassword $password -FernetKey $fernet
    throw 'E2E accepted a local database.'
} catch {
    if ($_.Exception.Message -notmatch 'E2E profile must use') { throw }
}
try {
    & $env:FIXTURE_SETUP -Role Bot -Environment Local -Configure -Settings @{AuthorizedUserId='42'} -FernetKey $fernet
    throw 'Bot accepted a Fernet key.'
} catch {
    if ($_.Exception.Message -notmatch 'FernetKey is unavailable') { throw }
}
Require (-not (Test-Path (Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch\bot'))) 'Invalid Bot profile was written.'

& $env:FIXTURE_SETUP -Role Bot -Environment Local -Configure -Settings @{LlmEnabled=$true} -OpenAIModel 'named-bot-model' -OpenAIApiKey $openai -TelegramBotToken $telegram -TelegramUserId 44
& $env:FIXTURE_SETUP -Role Bot -Environment Local
Require ($env:OPENAI_MODEL -ceq 'named-bot-model' -and $env:TELEGRAM_AUTHORIZED_USER_ID -ceq '44') 'Named Bot profile did not load.'
Require ($env:OPENAI_API_KEY -ceq 'initial-worker-api-fixture' -and $env:TELEGRAM_BOT_TOKEN -ceq '123:synthetic_worker_token') 'Named Bot secrets did not load.'
""",
    )
    assert "Loaded validated settings for Local/Worker" in output
    assert "initial-worker-api-fixture" not in output
    assert "replacement-worker-api-fixture" not in output


def test_named_feature_flags_allow_credentials_in_the_same_command(
    tmp_path: Path,
) -> None:
    output = exercise_setup(
        tmp_path,
        r"""
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = $env:FIXTURE_PROFILE_ROOT
$env:PATH = "$env:FIXTURE_PROFILE_ROOT;$env:PATH"
function Read-Host { throw 'Named configuration must not prompt.' }
function Protect($Value) {
    ConvertTo-SecureString $Value -AsPlainText -Force
}

$telegram = Protect '123:feature_fixture_token'
$openai = Protect 'feature-api-key-fixture'
$bot = @{Role='Bot'; Environment='Local'; Configure=$true; TelegramUserId='42'; OpenAIModel='fixture-model'; TelegramBotToken=$telegram; OpenAIApiKey=$openai}
$botDirectory = Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch\bot'
try {
    & $env:FIXTURE_SETUP @bot
    throw 'The Bot accepted a key with OpenAI disabled.'
} catch {
    if ($_.Exception.Message -notmatch 'OpenAIApiKey requires Bot OpenAI.*-LlmEnabled') { throw }
}
if (Test-Path $botDirectory) { throw 'A rejected update wrote a Bot profile.' }

& $env:FIXTURE_SETUP @bot -LlmEnabled $true -Settings @{LlmEnabled=$false}
& $env:FIXTURE_SETUP -Role Bot -Environment Local
if ($env:ESHOPI_LLM_ENABLED -cne 'true' -or $env:OPENAI_MODEL -cne 'fixture-model' -or $env:OPENAI_API_KEY -cne 'feature-api-key-fixture') {
    throw 'The Bot did not load the feature and credential together.'
}

try {
    & $env:FIXTURE_SETUP -Role Bot -Environment Local -Configure -EmailClassificationEnabled $true
    throw 'Bot classification was enabled without task management.'
} catch {
    if ($_.Exception.Message -notmatch 'classification controls require tasks') { throw }
}
$botKey = Join-Path $botDirectory 'OPENAI_API_KEY.xml'
$botKeyHash = (Get-FileHash $botKey).Hash
& $env:FIXTURE_SETUP -Role Bot -Environment Local -Configure -LlmEnabled $false
& $env:FIXTURE_SETUP -Role Bot -Environment Local
if ($env:ESHOPI_LLM_ENABLED -cne 'false' -or $env:OPENAI_API_KEY -or (Get-FileHash $botKey).Hash -ne $botKeyHash) {
    throw 'Disabling Bot OpenAI changed the saved key or kept it in the environment.'
}

$worker = @{
    Role='Worker'; Environment='E2E'; Configure=$true; TelegramUserId='42'; OpenAIModel='fixture-model'
    TelegramBotToken=$telegram; OpenAIApiKey=$openai
    DatabasePassword=(Protect 'fixture-password'); FernetKey=(Protect (('A' * 43) + '='))
}
& $env:FIXTURE_SETUP @worker -EmailClassificationEnabled $true
& $env:FIXTURE_SETUP -Role Worker -Environment E2E
if ($env:ESHOPI_EMAIL_CLASSIFICATION_ENABLED -cne 'true' -or $env:OPENAI_API_KEY -cne 'feature-api-key-fixture') {
    throw 'The Worker did not load classification and its credential together.'
}
try {
    & $env:FIXTURE_SETUP -Role Worker -Environment E2E -Configure -LlmEnabled $true
    throw 'Worker configuration accepted the Bot OpenAI flag.'
} catch {
    if ($_.Exception.Message -notmatch 'unsupported for this role') { throw }
}
& $env:FIXTURE_SETUP -Role Worker -Environment E2E -Configure -EmailClassificationEnabled $false
& $env:FIXTURE_SETUP -Role Worker -Environment E2E
if ($env:ESHOPI_EMAIL_CLASSIFICATION_ENABLED -cne 'false' -or $env:OPENAI_API_KEY) {
    throw 'Disabling Worker classification left the feature or secret enabled.'
}
""",
    )
    assert "Loaded validated settings for Local/Bot" in output
    assert "Loaded validated settings for E2E/Worker" in output
    assert "feature-api-key-fixture" not in output


def test_environment_configuration_prompts_once_and_preserves_role_isolation(
    tmp_path: Path,
) -> None:
    result = exercise_setup(
        tmp_path,
        r"""
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = $env:FIXTURE_PROFILE_ROOT
$env:PATH = "$env:FIXTURE_PROFILE_ROOT;$env:PATH"
$global:fixturePrompts = @{}

function Read-Host {
    param([string]$Prompt, [switch]$AsSecureString)
    if ($global:fixturePrompts.ContainsKey($Prompt)) { throw "Repeated prompt: $Prompt" }
    $global:fixturePrompts[$Prompt] = $true
    switch -Wildcard ($Prompt) {
        '*Telegram bot token' { return ConvertTo-SecureString '123:shared_fixture' -AsPlainText -Force }
        '*deployment Fernet key' { return ConvertTo-SecureString (('A' * 43) + '=') -AsPlainText -Force }
        '*Telegram user ID*' { return '42' }
        'Enable Bot OpenAI*' { return 'y' }
        'Enable Bot task management*' { return 'y' }
        'Enable AI email classification*' { return 'y' }
        'OpenAI Responses model for Bot*' { return 'bot-model' }
        'OpenAI Responses model for Worker*' { return 'worker-model' }
        'Shared PostgreSQL host*' { return 'localhost' }
        'Shared PostgreSQL port*' { return '5590' }
        'Shared PostgreSQL database*' { return 'isolated_fixture' }
        'PostgreSQL password for *' { return ConvertTo-SecureString ($Prompt.Split(' ')[-1] + '-fixture') -AsPlainText -Force }
        'OpenAI API key for *' { return ConvertTo-SecureString ($Prompt.Split(' ')[-1] + '-api-fixture') -AsPlainText -Force }
        default { throw "Unexpected prompt: $Prompt" }
    }
}

& $env:FIXTURE_SETUP -Environment Local -Configure
function Read-Host { throw 'Repeating environment setup must not prompt.' }
& $env:FIXTURE_SETUP -Role All -Environment Local -Configure

& $env:FIXTURE_SETUP -Role Bot -Environment Local
$database = [uri]$env:ESHOPI_DATABASE_URL
if ($database.UserInfo -cne 'eshopi_bot:eshopi_bot-fixture' -or
    $database.Port -ne 5590 -or $env:OPENAI_API_KEY -cne 'Bot-api-fixture' -or
    $env:OPENAI_MODEL -cne 'bot-model' -or $env:ESHOPI_EMAIL_CLASSIFICATION_ENABLED -cne 'true' -or
    $env:TELEGRAM_BOT_TOKEN -cne '123:shared_fixture' -or $env:ESHOPI_CREDENTIAL_KEY) { throw 'Bot isolation failed.' }

& $env:FIXTURE_SETUP -Role Worker -Environment Local
$database = [uri]$env:ESHOPI_DATABASE_URL
if ($database.UserInfo -cne 'eshopi_worker:eshopi_worker-fixture' -or
    $database.Host -cne 'localhost' -or $database.AbsolutePath -cne '/isolated_fixture' -or
    $env:OPENAI_API_KEY -cne 'Worker-api-fixture' -or $env:OPENAI_MODEL -cne 'worker-model' -or
    $env:TELEGRAM_AUTHORIZED_USER_ID -cne '42' -or $env:ESHOPI_EMAIL_CLASSIFICATION_ENABLED -cne 'true' -or
    $env:TELEGRAM_BOT_TOKEN -cne '123:shared_fixture') { throw 'Worker isolation failed.' }
$workerKey = $env:ESHOPI_CREDENTIAL_KEY

& $env:FIXTURE_SETUP -Role CredentialOperator -Environment Local
$database = [uri]$env:ESHOPI_DATABASE_URL
if ($database.UserInfo -cne 'eshopi_credential_operator:eshopi_credential_operator-fixture' -or
    $database.Port -ne 5590 -or $env:TELEGRAM_BOT_TOKEN -or $env:OPENAI_API_KEY -or
    $env:ESHOPI_CREDENTIAL_KEY -cne $workerKey) { throw 'Operator isolation failed.' }
""",
    )
    assert "Saved protected profile for Local/CredentialOperator." in result
    assert "123:shared_fixture" not in result


def test_environment_configuration_reuses_existing_keys_and_rejects_mismatch(
    tmp_path: Path,
) -> None:
    result = exercise_setup(
        tmp_path,
        r"""
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = $env:FIXTURE_PROFILE_ROOT
$env:PATH = "$env:FIXTURE_PROFILE_ROOT;$env:PATH"
function Protect($Value) { ConvertTo-SecureString $Value -AsPlainText -Force }
$existingFernet = ('A' * 43) + '='
& $env:FIXTURE_SETUP -Role Worker -Environment E2E -Configure -TelegramUserId 42 -TelegramBotToken (Protect '123:existing_fixture') -FernetKey (Protect $existingFernet) -DatabasePassword (Protect 'worker-fixture')
$profileRoot = Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch\e2e'
$workerPath = Join-Path $profileRoot 'worker'
$before = @(Get-ChildItem -LiteralPath $workerPath -File | Get-FileHash)

function Read-Host {
    param([string]$Prompt, [switch]$AsSecureString)
    if ($Prompt -like 'Enable Bot OpenAI*') { return 'n' }
    if ($Prompt -eq 'PostgreSQL password for eshopi_credential_operator') { return Protect 'operator-fixture' }
    throw "Unexpected or shared prompt: $Prompt"
}
& $env:FIXTURE_SETUP -Environment E2E -Configure

$comparison = Compare-Object $before @(Get-ChildItem -LiteralPath $workerPath -File | Get-FileHash) -Property Path,Hash
if ($comparison) { throw 'The existing Worker profile was rewritten.' }
& $env:FIXTURE_SETUP -Role Bot -Environment E2E
if ($env:TELEGRAM_BOT_TOKEN -cne '123:existing_fixture' -or $env:TELEGRAM_AUTHORIZED_USER_ID -cne '42' -or
    $env:ESHOPI_DATABASE_URL -or $env:ESHOPI_CREDENTIAL_KEY) { throw 'The existing identity was not reused safely.' }
& $env:FIXTURE_SETUP -Role CredentialOperator -Environment E2E
if ($env:ESHOPI_CREDENTIAL_KEY -cne $existingFernet) { throw 'The existing deployment key was not reused.' }

& $env:FIXTURE_SETUP -Role CredentialOperator -Environment E2E -Configure -FernetKey (Protect (('B' * 42) + 'A='))
$operatorKey = Join-Path $profileRoot 'credential-operator\ESHOPI_CREDENTIAL_KEY.xml'
$operatorKeyHash = (Get-FileHash $operatorKey).Hash
try {
    & $env:FIXTURE_SETUP -Environment E2E -Configure
    throw 'Environment setup accepted different deployment keys.'
} catch {
    if ($_.Exception.Message -notmatch 'Existing profiles disagree on ESHOPI_CREDENTIAL_KEY') { throw }
}
if ((Get-FileHash $operatorKey).Hash -ne $operatorKeyHash) { throw 'The mismatched key was overwritten.' }
""",
    )
    assert "Saved protected profile for E2E/Worker." in result
    assert "123:existing_fixture" not in result
