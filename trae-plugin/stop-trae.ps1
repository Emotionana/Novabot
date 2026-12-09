$ports = @(9230, 9231)
foreach ($port in $ports) {
  $p = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -First 1
  if ($p) { Stop-Process -Id $p -Force; Write-Host "stopped $port (pid $p)" }
  else { Write-Host "not running: $port" }
}
