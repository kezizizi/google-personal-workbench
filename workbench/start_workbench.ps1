param(
    [switch]$Restart,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$port = 18765
$url = "http://127.0.0.1:$port"
$py = "C:\Users\gzk16\.workbuddy\binaries\python\envs\wechat\Scripts\python.exe"
$srv = Join-Path $PSScriptRoot "server.py"
$root = Split-Path -Parent $PSScriptRoot

if (Test-Path -LiteralPath (Join-Path $root ".git") -PathType Leaf) {
    throw "Use WORKBENCH_MODE=test from a Git worktree."
}
if (-not (Test-Path -LiteralPath $py -PathType Leaf)) {
    throw "Workbench Python not found: $py"
}

$listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    if ($listener.Count -gt 1 -or $owner.Name -ne "python.exe" -or
        $owner.CommandLine -notmatch ([regex]::Escape('"' + $srv + '"'))) {
        throw "Port $port is occupied by a different process."
    }
    if ($Restart) {
        Stop-Process -Id $owner.ProcessId -ErrorAction Stop
        Wait-Process -Id $owner.ProcessId -Timeout 10 -ErrorAction SilentlyContinue
    }
}

if (-not $listener -or $Restart) {
    $env:WORKBENCH_MODE = "production"
    $env:WORKBENCH_PORT = "$port"
    Start-Process -FilePath $py -ArgumentList ('"' + $srv + '"') -WindowStyle Hidden
}

$ready = $false
for ($i = 0; $i -lt 20; $i++) {
    try {
        $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 2
        if ($health.ok -and $health.mode -eq "production" -and $health.port -eq $port) {
            $ready = $true
            break
        }
    } catch {}
    Start-Sleep -Milliseconds 300
}
if (-not $ready) {
    throw "Workbench health check failed at $url/api/health."
}
if (-not $NoBrowser) {
    Start-Process "$url/"
}
