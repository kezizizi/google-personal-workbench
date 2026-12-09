param(
    [switch]$Restart,
    [switch]$NoBrowser,
    [switch]$Check
)

$ErrorActionPreference = "Stop"
$serverPath = Join-Path $PSScriptRoot "server.py"
$root = Split-Path -Parent $PSScriptRoot
$candidates = @(
    (Get-Command py.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
    (Get-Command python.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -ExpandProperty Source)
    (Join-Path $root "runtime\python.exe")
    (Join-Path $root "runtime\python\python.exe")
)
$python = $null
foreach ($candidate in $candidates) {
    if (-not $candidate -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
    $launcherArgs = @()
    if ((Split-Path -Leaf $candidate) -eq 'py.exe') { $launcherArgs = @('-3.15') }
    $detected = & $candidate @launcherArgs -c 'import sys; print(sys.executable) if sys.version_info >= (3, 15) else sys.exit(1)'
    if ($LASTEXITCODE -eq 0 -and $detected) {
        $python = $detected
        break
    }
}
if (-not $python) {
    throw "Python 3.15+ required. Install Python 3.15 (py install 3.15) or provide runtime\python\python.exe."
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $settings = & $python -X utf8 -c 'import config,json; print(json.dumps(dict(port=config.PORT, mode=config.WORKBENCH_MODE, profile=config.RUNTIME_PROFILE, google=config.google_available(), google_error=config.GOOGLE_CONFIG_ERROR)))'
    if ($LASTEXITCODE -ne 0) { throw "Unable to load Workbench settings." }
    $settings = $settings | ConvertFrom-Json
} finally {
    Pop-Location
}

$port = $settings.port
$url = "http://127.0.0.1:$port"
if ($Check) {
    Write-Output "Python: $python"
    Write-Output "Workbench: $url ($($settings.profile), $($settings.mode))"
    Write-Output "Google connection configured: $($settings.google)"
    if ($settings.google_error) { Write-Warning $settings.google_error }
    Write-Output "Environment check passed."
    exit 0
}

$listeners = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count -gt 0) {
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listeners[0].OwningProcess)"
    if ($listeners.Count -ne 1 -or -not $owner -or
        $owner.Name -notin @("python.exe", "pythonw.exe") -or
        $owner.CommandLine -notmatch ([regex]::Escape('"' + $serverPath + '"'))) {
        throw "Port $port is occupied by a different process. Set WORKBENCH_PORT to a free port."
    }
    if ($Restart) {
        # Keep the running interpreter only when it still meets the version floor; an older one
        # (for example after a Python upgrade) must not carry over into the restarted server.
        if ($owner.ExecutablePath -and (Test-Path -LiteralPath $owner.ExecutablePath -PathType Leaf)) {
            & $owner.ExecutablePath -c 'import sys; sys.exit(0 if sys.version_info >= (3, 15) else 1)'
            if ($LASTEXITCODE -eq 0) { $python = $owner.ExecutablePath }
        }
        Stop-Process -Id $owner.ProcessId -ErrorAction Stop
        Wait-Process -Id $owner.ProcessId -Timeout 10 -ErrorAction SilentlyContinue
    }
}

if ($listeners.Count -eq 0 -or $Restart) {
    $previousPort = $env:WORKBENCH_PORT
    try {
        $env:WORKBENCH_PORT = "$port"
        $process = Start-Process -FilePath $python -ArgumentList ('-X utf8 "' + $serverPath + '"') -WorkingDirectory $root -WindowStyle Hidden -PassThru
    } finally {
        $env:WORKBENCH_PORT = $previousPort
    }
}

for ($i = 0; $i -lt 20; $i++) {
    try {
        $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 2
        if ($health.ok -and $health.mode -eq $settings.mode -and $health.profile -eq $settings.profile -and $health.port -eq $port) {
            Write-Output "Workbench ready: $url/"
            if (-not $NoBrowser) { Start-Process "$url/" }
            return
        }
    } catch {}
    if ($process -and $process.HasExited) { break }
    Start-Sleep -Milliseconds 300
}
throw "Workbench health check failed at $url/api/health. See 01_state\workbench.log."
