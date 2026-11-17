[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port,
    [switch]$RunTests
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
$pythonProbe = 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 15) and sys.maxsize > 2**32 else 1)'

function Test-PythonRuntime {
    param([string]$Executable, [string[]]$LaunchArguments = @())
    try {
        & $Executable @LaunchArguments -c $pythonProbe *> $null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

function Find-PythonRuntime {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($version in @('-3.11', '-3.12', '-3.13', '-3.14')) {
            if (Test-PythonRuntime -Executable $launcher.Source -LaunchArguments @($version)) {
                return [pscustomobject]@{ Executable = $launcher.Source; Arguments = @($version) }
            }
        }
    }
    foreach ($name in @('python.exe', 'python3.exe')) {
        $candidate = Get-Command $name -ErrorAction SilentlyContinue
        # Do not open the Microsoft Store when only an app-execution alias exists.
        if ($candidate -and $candidate.Source -notmatch '\\Microsoft\\WindowsApps\\' -and
            (Test-PythonRuntime -Executable $candidate.Source)) {
            return [pscustomobject]@{ Executable = $candidate.Source; Arguments = @() }
        }
    }
    throw 'Install 64-bit Python 3.11-3.14 from https://www.python.org/downloads/windows/ and rerun set_up.bat.'
}

function Invoke-ProjectPython {
    param([string[]]$CommandArguments, [string]$FailureMessage)
    & $venvPython @CommandArguments
    if ($LASTEXITCODE -ne 0) { throw $FailureMessage }
}

Push-Location -LiteralPath $repoRoot
try {
    if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitOperatingSystem) {
        throw 'This installer requires 64-bit Windows. See README.md for an existing PostgreSQL setup.'
    }
    foreach ($requiredFile in @('manage.py', 'requirements.txt', 'apps\storage\migrations\0001_initial.py')) {
        if (-not (Test-Path -LiteralPath $requiredFile -PathType Leaf)) {
            throw "Incomplete checkout: missing $requiredFile."
        }
    }

    Write-Host '[1/5] Preparing Python environment...'
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
        if (-not (Test-PythonRuntime -Executable $venvPython)) {
            throw 'The existing .venv needs 64-bit Python 3.11-3.14. Rename it and rerun; it has not been deleted.'
        }
    } else {
        $runtime = Find-PythonRuntime
        $launchArguments = @($runtime.Arguments) + @('-m', 'venv', (Join-Path $repoRoot '.venv'))
        & $runtime.Executable @launchArguments
        if ($LASTEXITCODE -ne 0) { throw 'Could not create .venv. Install Python with venv support and retry.' }
    }
    Invoke-ProjectPython -CommandArguments @('--version') -FailureMessage 'Python did not start.'

    Write-Host '[2/5] Installing project dependencies...'
    Invoke-ProjectPython -CommandArguments @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', 'requirements.txt') -FailureMessage 'Dependency installation failed. Check the network and rerun set_up.bat.'

    Write-Host '[3/5] Preparing local PostgreSQL (first download is about 370 MiB)...'
    $databaseArguments = @('scripts\postgres.py', 'init')
    if ($PSBoundParameters.ContainsKey('Port')) {
        $databaseArguments += @('--port', $Port.ToString())
    }
    Invoke-ProjectPython -CommandArguments $databaseArguments -FailureMessage 'PostgreSQL setup failed. See .local\postgres.log. Existing data has not been reset.'

    Write-Host '[4/5] Applying database migrations...'
    Invoke-ProjectPython -CommandArguments @('manage.py', 'migrate', '--noinput') -FailureMessage 'Database migrations failed.'

    Write-Host '[5/5] Checking Django and database configuration...'
    Invoke-ProjectPython -CommandArguments @('manage.py', 'check', '--database', 'default') -FailureMessage 'Django database checks failed.'

    if ($RunTests) {
        Write-Host 'Running tests in a separate test database...'
        Invoke-ProjectPython -CommandArguments @('manage.py', 'test', 'apps.storage.tests', '--noinput') -FailureMessage 'Database tests failed.'
    }
    Write-Host ''
    Write-Host 'Setup complete. PostgreSQL is running and the database tables are ready.' -ForegroundColor Green
    Write-Host 'Local connection settings: .env (contains private credentials; do not commit).'
    Write-Host 'It is safe to rerun set_up.bat after pulling updates.'
} catch {
    Write-Host "Setup failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
} finally {
    Pop-Location
}
