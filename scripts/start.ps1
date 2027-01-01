. (Join-Path $PSScriptRoot 'common.ps1')
Invoke-BoardTraceRuntime 'start'
$boardTraceHome = Get-BoardTraceHome
$settings = Get-Content -LiteralPath (Join-Path $boardTraceHome 'installation.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($settings.mode -eq 'project') {
    $diagnosticFolder = Join-Path $boardTraceHome "releases/$($settings.release)/project"
    Write-Output "Codex: codex -C `"$diagnosticFolder`""
} elseif ($settings.mode -eq 'plugin') {
    $diagnosticFolder = Join-Path $boardTraceHome "releases/$($settings.release)/workspace"
    Write-Output "Codex: codex -C `"$diagnosticFolder`""
}
