$ErrorActionPreference = 'Stop'

function Get-BoardTraceHome {
    if ($env:BOARDTRACE_HOME) {
        if (-not [IO.Path]::IsPathRooted($env:BOARDTRACE_HOME)) { throw 'BOARDTRACE_HOME must be absolute.' }
        return [IO.Path]::GetFullPath($env:BOARDTRACE_HOME)
    }
    if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA is required.' }
    return (Join-Path $env:LOCALAPPDATA 'BoardTrace')
}

function Invoke-BoardTraceRuntime([string]$Action) {
    $boardTraceHome = Get-BoardTraceHome
    $settingsFile = Join-Path $boardTraceHome 'installation.json'
    if (-not (Test-Path -LiteralPath $settingsFile -PathType Leaf)) {
        throw 'Run scripts/setup.ps1 from the BoardTrace release first.'
    }
    $settings = Get-Content -LiteralPath $settingsFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($settings.format -ne 1 -or $settings.release -notmatch '^\d+\.\d+\.\d+-[a-f0-9]{16}$') {
        throw 'BoardTrace installation metadata is invalid.'
    }
    $runtime = Join-Path $boardTraceHome "releases/$($settings.release)/venv/Scripts/python.exe"
    if (-not (Test-Path -LiteralPath $runtime -PathType Leaf)) { throw 'The runtime is missing. Run setup again.' }
    & $runtime -I -m boardtrace.installed --home $boardTraceHome $Action
    if ($LASTEXITCODE -ne 0) { throw "BoardTrace $Action failed." }
}
