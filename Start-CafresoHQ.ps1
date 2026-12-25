<#
  Start-CafresoHQ.ps1 — Windows launcher.

  Runs the WHOLE CafresoHQ stack inside WSL (so hermes + every agent CLI is
  unix-native and the Projects terminal works), then opens the browser once the
  backend is listening. On native Windows, Hermes (a unix-only Python package)
  cannot run, which is exactly why we host the stack in WSL.

  Requires: WSL with Ubuntu, python3, and (optionally) the hermes CLI. See
  Start-CafresoHQ.sh for the unix-side logic.
#>
$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot

# The office on this port, or $null. An answer from any other program is not one.
function Get-Office([int]$p) {
  try {
    $h = Invoke-RestMethod -Uri "http://localhost:$p/health" -TimeoutSec 2
    if ($h.status -eq 'ok' -and $h.apiVersion) { return $h }
  } catch { }
  return $null
}

# Can the office have this port, seen from Windows? WSL cannot tell: a Windows
# program holding it is invisible from inside.
function Test-PortFree([int]$p) {
  $c = New-Object System.Net.Sockets.TcpClient
  try { if ($c.ConnectAsync('127.0.0.1', $p).Wait(400) -and $c.Connected) { return $false } } catch { } finally { $c.Dispose() }
  $l = New-Object System.Net.Sockets.TcpListener ([System.Net.IPAddress]::Loopback), $p
  try { $l.Start(); return $true } catch { return $false } finally { $l.Stop() }
}

# Same ten ports as first_run.py, electron/launcher.js and ai.cafreso.com.
$port = 0
foreach ($p in 8787..8796) {
  if (Test-PortFree $p) { if (-not $port) { $port = $p } }
  elseif (Get-Office $p) {
    Write-Host "Your office is already running -> http://localhost:$p/hq.html" -ForegroundColor Green
    Start-Process "http://localhost:$p/hq.html"
    exit 0
  }
}
if (-not $port) {
  Write-Host "Ports 8787 to 8796 are all in use by other programs. Close one and start CafresoHQ again." -ForegroundColor Yellow
  exit 1
}

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
  Write-Host "Running from source on Windows needs WSL (wsl --install -d Ubuntu)." -ForegroundColor Yellow
  Write-Host "The CafresoHQ app needs nothing else installed. Opening its download page..."
  Start-Process "https://cafreso.com/download"
  exit 1
}

Write-Host "Starting CafresoHQ in WSL ($repo)..." -ForegroundColor Cyan

# Launch serve.py inside WSL in its own window so logs stay visible. We pipe the
# script through `tr -d '\r'` so CRLF line endings (from Windows/git) can't break
# the shell, and use a login+interactive shell so ~/.local/bin (hermes) is on PATH.
Start-Process wsl.exe -ArgumentList @(
  '--cd', $repo, '-e', 'bash', '-lic',
  "tr -d '\r' < Start-CafresoHQ.sh | CAFRESOHQ_NO_OPEN=1 PORT=$port bash -s"
)

# Wait for the backend to bind, then open the browser. The boot screen covers
# any remaining warm-up time.
$ok = $false
for ($i = 0; $i -lt 60; $i++) {
  if (Get-Office $port) { $ok = $true; break }
  Start-Sleep -Milliseconds 700
}

Start-Process "http://localhost:$port/hq.html"
if ($ok) {
  Write-Host "CafresoHQ is up → http://localhost:$port/hq.html" -ForegroundColor Green
} else {
  Write-Host "Backend still warming up — the boot screen will connect when it's ready." -ForegroundColor Yellow
}
