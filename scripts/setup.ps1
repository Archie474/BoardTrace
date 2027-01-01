[CmdletBinding()]
param(
    [string]$Python = 'python',
    [ValidateSet('plugin','project','runtime')][string]$Mode = 'plugin',
    [ValidateRange(1,65535)][int]$Port,
    [switch]$InstallDependencies,
    [switch]$AutoStart,
    [string]$EdaCli,
    [string]$EdaSources
)

. (Join-Path $PSScriptRoot 'common.ps1')
if (-not (Get-Command $Python -CommandType Application -ErrorAction SilentlyContinue)) {
    throw 'Install Windows x64 CPython 3.12, or pass -Python with its executable path.'
}
& $Python -I -c "import sys,platform; sys.exit(not (sys.platform=='win32' and sys.version_info[:2]==(3,12) and platform.machine().upper()=='AMD64'))"
if ($LASTEXITCODE -ne 0) { throw 'BoardTrace requires Windows x64 CPython 3.12.' }
$packageRoot = Split-Path $PSScriptRoot -Parent
if (-not (Test-Path -LiteralPath (Join-Path $packageRoot 'release.json') -PathType Leaf)) {
    if (-not $InstallDependencies) {
        if ((Read-Host 'Build from this clone, fetch locked build dependencies, and install? [y/N]') -ne 'y') {
            throw 'Download the prebuilt ZIP for offline setup or approve the source build.'
        }
        $InstallDependencies = $true
    }
    $buildFolder = Join-Path $packageRoot ('.runtime/release-' + [Guid]::NewGuid().ToString('N'))
    & $Python -I (Join-Path $PSScriptRoot 'build_release.py') --output $buildFolder
    if ($LASTEXITCODE -ne 0) { throw 'Release build failed. Check the source-build prerequisites in README.md.' }
    $archive = Get-ChildItem -LiteralPath $buildFolder -Filter 'BoardTrace-*-windows-x64.zip' -File | Select-Object -First 1
    $packageRoot = Join-Path $buildFolder 'package'
    Expand-Archive -LiteralPath $archive.FullName -DestinationPath $packageRoot
}
$setupArgs = @('setup', '--mode', $Mode)
if ($PSBoundParameters.ContainsKey('Port')) { $setupArgs += @('--port', $Port) }
if ($InstallDependencies) { $setupArgs += '--install-dependencies' }
if ($AutoStart) { $setupArgs += '--auto-start' }
if ($EdaCli) { $setupArgs += @('--eda-cli', $EdaCli) }
if ($EdaSources) { $setupArgs += @('--eda-sources', $EdaSources) }
& $Python -I (Join-Path $packageRoot 'scripts/install.py') @setupArgs
if ($LASTEXITCODE -ne 0) { throw 'BoardTrace setup did not complete.' }
