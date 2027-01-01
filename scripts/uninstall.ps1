[CmdletBinding()]
param([string]$Python = 'python', [switch]$RemoveRuntime)

. (Join-Path $PSScriptRoot 'common.ps1')
$removeArgs = @('uninstall')
if ($RemoveRuntime) { $removeArgs += '--remove-runtime' }
& $Python -I (Join-Path $PSScriptRoot 'install.py') @removeArgs
if ($LASTEXITCODE -ne 0) { throw 'BoardTrace uninstall did not complete.' }
