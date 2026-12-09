$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$node = (Get-Command node -ErrorAction SilentlyContinue).Source
if (-not $node) {
  $rtRoot = Join-Path $env:USERPROFILE '.dsh\dsh-runtimes'
  if (Test-Path $rtRoot) {
    $hit = Get-ChildItem $rtRoot -Recurse -Filter 'node.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($hit) { $node = $hit.FullName }
  }
}
if (-not $node -and (Test-Path 'C:\Program Files\nodejs\node.exe')) { $node = 'C:\Program Files\nodejs\node.exe' }
if (-not $node) { throw 'Node.js not found. Please install Node.js 20+ or DSH runtime first.' }
$gw = Join-Path $root 'trae-gateway'
$br = Join-Path $root 'novabot-trae-bridge'

function Test-Port($port) {
  return [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

if (-not (Test-Port 9231)) {
  New-Item -ItemType Directory -Force -Path (Join-Path $gw 'logs') | Out-Null
  Start-Process -FilePath $node -ArgumentList @('server.mjs') -WorkingDirectory $gw `
    -RedirectStandardOutput (Join-Path $gw 'logs\gateway.out.log') `
    -RedirectStandardError (Join-Path $gw 'logs\gateway.err.log') -WindowStyle Hidden
  Write-Host 'started workbuddy-gateway on 9231'
} else { Write-Host 'workbuddy-gateway already on 9231' }

Start-Sleep -Seconds 2
if (-not (Test-Port 9230)) {
  Start-Process -FilePath $node -ArgumentList @('index.js') -WorkingDirectory $br `
    -RedirectStandardOutput (Join-Path $br 'bridge.out.log') `
    -RedirectStandardError (Join-Path $br 'bridge.err.log') -WindowStyle Hidden
  Write-Host 'started novabot-trae-bridge on 9230'
} else { Write-Host 'novabot-trae-bridge already on 9230' }

Start-Sleep -Seconds 2
Get-NetTCPConnection -State Listen -LocalPort 9230,9231 -ErrorAction SilentlyContinue |
  Select-Object LocalPort, OwningProcess
