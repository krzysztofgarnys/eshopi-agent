#Requires -Version 5.1
[CmdletBinding()]
param([switch]$ValidateOnly)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'start-common.ps1')
exit (Start-EshopiProcess -Component worker -ValidateOnly:$ValidateOnly)
