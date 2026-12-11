#Requires -Version 7
<#
.SYNOPSIS
  Build a private preview package using the portable Python builder.
.DESCRIPTION
  Needs Python 3.12+, Docker and internet access. Does not publish or deploy.
  See release/README.md. Windows and Azure installation remain unverified.
#>
param(
    [string]$OutputDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'dist'),
    [switch]$AllowDirty,
    [switch]$SkipScan
)
$ErrorActionPreference = 'Stop'
$arguments = @((Join-Path $PSScriptRoot 'build_package.py'), '--output-dir', $OutputDir)
if ($AllowDirty) { $arguments += '--allow-dirty' }
if ($SkipScan) { $arguments += '--skip-scan' }
& python @arguments
if ($LASTEXITCODE -ne 0) { throw 'Package preparation failed. Read the build output; nothing was published.' }
