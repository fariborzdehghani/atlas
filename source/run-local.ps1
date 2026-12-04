[CmdletBinding()]
param(
    [switch]$Build,
    [switch]$NoBrowser,
    [switch]$CheckOnly,
    [ValidateRange(10, 600)]
    [int]$StartupTimeoutSeconds = 120
)

$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
$python = Join-Path $repoRoot '.venv/Scripts/python.exe'
$frontend = Join-Path $repoRoot 'frontend'
$logs = Join-Path $repoRoot 'logs'
$previousLocation = Get-Location

try {
    Set-Location -LiteralPath $repoRoot
    foreach ($required in @($python, (Join-Path $repoRoot '.env'))) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
            throw "Required file is missing: $required. See README.md for local setup."
        }
    }

    # Read only the fields needed for startup. Never print a connection URL or key.
    $preflight = @'
import json, os, socket, sys
from urllib.parse import urlsplit
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

config = {**dotenv_values('.env'), **os.environ}
def enabled(name, default):
    return str(config.get(name, default)).lower() in ('true', '1', 'yes', 'on')
def fail(message):
    print(message)
    sys.exit(1)
def reachable(host, port, label):
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
    except OSError:
        fail(label + ' is unreachable. Start the configured service or update the Atlas .env, then try again.')

try:
    db = make_url(config.get('RAG_DATABASE_URL') or '')
    if db.get_backend_name() != 'postgresql' or not db.host:
        fail('RAG_DATABASE_URL must select the dedicated PostgreSQL application database.')
    if not enabled('RAG_SERVE_FRONTEND', 'false'):
        fail('This launcher requires RAG_SERVE_FRONTEND=true in the existing .env.')
    base = (config.get('RAG_BASE_PATH') or urlsplit(config.get('RAG_PUBLIC_URL') or '').path).rstrip('/')
    if base and (not base.startswith('/') or any(c in base for c in '?#')):
        fail('The configured application base path is invalid.')
    reachable(db.host, db.port or 5432, 'Configured PostgreSQL connection')
    qdrant = config.get('RAG_QDRANT_URL') or ''
    managed_qdrant = qdrant.rstrip('/') == 'http://127.0.0.1:6345'
    if not enabled('RAG_QDRANT_READ_ONLY', 'true') and not managed_qdrant:
        fail('Writable Qdrant must use the dedicated local instance at http://127.0.0.1:6345.')
    if qdrant and not managed_qdrant:
        target = urlsplit(qdrant)
        if target.scheme not in ('http', 'https') or not target.hostname:
            fail('RAG_QDRANT_URL must be an HTTP(S) URL.')
        reachable(target.hostname, target.port or (443 if target.scheme == 'https' else 80),
                  'Configured read-only Qdrant connection')
    print(json.dumps({'base_path': base, 'managed_qdrant': managed_qdrant}))
except SystemExit:
    raise
except Exception:
    fail('Could not validate local configuration. Check .env and backend dependencies; credentials were not displayed.')
'@
    $configurationOutput = $preflight | & $python -
    if ($LASTEXITCODE -ne 0) { throw ($configurationOutput -join [Environment]::NewLine) }
    $configuration = ($configurationOutput -join '') | ConvertFrom-Json
    $appUrl = 'http://127.0.0.1:8781' + $configuration.base_path
    $healthUrl = $appUrl + '/api/health'

    if ($configuration.managed_qdrant) {
        $qdrantDirectory = Join-Path $repoRoot 'data/local-qdrant'
        $qdrantExecutable = Join-Path $qdrantDirectory 'bin/qdrant.exe'
        $qdrantConfig = Join-Path $repoRoot 'local/qdrant.yaml'
        if (-not (Test-Path -LiteralPath $qdrantExecutable -PathType Leaf)) {
            throw 'The local Qdrant executable is missing from data/local-qdrant/bin.'
        }
        $qdrantListeners = @(Get-NetTCPConnection -State Listen -LocalPort 6345 -ErrorAction SilentlyContinue)
        foreach ($listener in $qdrantListeners) {
            $qdrantOwner = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $listener.OwningProcess)
            if ($qdrantOwner.ExecutablePath -ne [IO.Path]::GetFullPath($qdrantExecutable) -or
                $listener.LocalAddress -ne '127.0.0.1' -or
                -not $qdrantOwner.CommandLine.Contains($qdrantConfig)) {
                throw 'Port 6345 belongs to a different or unverifiable Qdrant instance.'
            }
        }
        if ($qdrantListeners.Count -eq 0 -and -not $CheckOnly) {
            New-Item -ItemType Directory -Path $logs -Force | Out-Null
            $qdrant = Start-Process -FilePath $qdrantExecutable -ArgumentList ('--config-path "' + $qdrantConfig + '"') `
                -WorkingDirectory $qdrantDirectory -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput (Join-Path $logs 'local-qdrant.out.log') `
                -RedirectStandardError (Join-Path $logs 'local-qdrant.err.log')
            $qdrantDeadline = [DateTime]::UtcNow.AddSeconds($StartupTimeoutSeconds)
            do {
                try {
                    Invoke-WebRequest -Uri 'http://127.0.0.1:6345/readyz' -TimeoutSec 2 | Out-Null
                    break
                } catch {
                    $qdrant.Refresh()
                    if ($qdrant.HasExited -or [DateTime]::UtcNow -ge $qdrantDeadline) {
                        throw 'Local Qdrant did not start. See logs/local-qdrant.err.log and logs/local-qdrant.out.log.'
                    }
                    Start-Sleep -Milliseconds 250
                }
            } while ($true)
            Write-Host 'Started the dedicated local Qdrant index.'
        } elseif ($qdrantListeners.Count -eq 0) {
            Write-Host 'The local Qdrant instance will be started by the launcher.'
        }
    }

    # Verify the actual listener, rather than a launcher PID. Never stop a process.
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 8781 -ErrorAction SilentlyContinue)
    foreach ($listener in $listeners) {
        $owner = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $listener.OwningProcess)
        $expectedPython = [IO.Path]::GetFullPath($python)
        # A venv launcher can spawn its base Python; verify its venv parent as well.
        $parent = $null
        if ($owner -and $owner.ParentProcessId) {
            $parent = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $owner.ParentProcessId)
        }
        $projectPython = $owner -and (
            $owner.ExecutablePath -eq $expectedPython -or
            ($parent -and $parent.ExecutablePath -eq $expectedPython -and
             $parent.CommandLine -match '\buvicorn\s+app\.main:app\b')
        )
        if (-not $projectPython -or $owner.CommandLine -notmatch '\buvicorn\s+app\.main:app\b' -or
            $owner.CommandLine -notmatch '--port\s+8781\b') {
            throw 'Port 8781 belongs to another or unverifiable process. No process was stopped.'
        }
    }

    $needsBuild = $Build -or -not (Test-Path -LiteralPath (Join-Path $frontend 'out/index.html'))
    if ($CheckOnly) {
        Write-Host 'Configuration and service connections checked successfully.'
        if ($needsBuild) { Write-Host 'The frontend will be built on startup (Node.js and npm are required).' }
        Write-Host "Application URL: $appUrl/"
        return
    }

    if ($needsBuild) {
        $npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
        if (-not $npm) { throw 'Node.js and npm are required to build the frontend. Install Node.js, then retry.' }
        Push-Location -LiteralPath $frontend
        try {
            if (-not (Test-Path -LiteralPath 'node_modules/next/package.json')) {
                & $npm ci
                if ($LASTEXITCODE -ne 0) { throw 'npm ci failed. The application was not started.' }
            }
            & $npm run build
            if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed. The application was not started.' }
        } finally {
            Pop-Location
        }
    }

    $process = $null
    if ($listeners.Count -eq 0) {
        New-Item -ItemType Directory -Path $logs -Force | Out-Null
        $process = Start-Process -FilePath $python -ArgumentList @(
            '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8781', '--log-level', 'info'
        ) -WorkingDirectory (Join-Path $repoRoot 'backend') -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $logs 'local-api.out.log') `
            -RedirectStandardError (Join-Path $logs 'local-api.err.log')
        Write-Host 'Starting the local API...'
    } else {
        Write-Host 'The local API is already running; reusing it.'
    }

    $deadline = [DateTime]::UtcNow.AddSeconds($StartupTimeoutSeconds)
    $healthy = $false
    do {
        try {
            $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 3
            $healthy = $health.status -eq 'ok' -and $health.version -eq '1.0.0'
        } catch {
            $healthy = $false
        }
        if ($healthy) { break }
        if ($process) {
            $process.Refresh()
            if ($process.HasExited) { break }
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)

    if (-not $healthy) {
        throw 'The local API did not become healthy. See logs/local-api.err.log. It may still be starting; rerun this script to check it.'
    }

    Write-Host "Atlas is running: $appUrl/"
    Write-Host 'Sign in with your Atlas account. If enabled, V5 registration status appears in the admin overview.'
    Write-Host 'Logs: logs/local-api.out.log and logs/local-api.err.log'
    if ($Build) { Write-Host 'Hard-refresh the browser (Ctrl+F5) to load the rebuilt frontend.' }
    if (-not $NoBrowser) { Start-Process ($appUrl + '/') }
} catch {
    Write-Host ("Startup failed: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
} finally {
    Set-Location -LiteralPath $previousLocation.Path
}
