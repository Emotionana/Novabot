$ErrorActionPreference = 'Stop'
$h = @{ Authorization = 'Bearer novabot-trae-local'; 'Content-Type' = 'application/json' }
$body = @{
  protocol = 1
  session_id = 'probe:1'
  account_id = 'probe'
  system = 'Reply with exactly: OK'
  messages = @(@{ role = 'user'; content = 'Reply with exactly: OK' })
} | ConvertTo-Json -Depth 5
$r = Invoke-RestMethod 'http://127.0.0.1:9230/novabot/api/chat' -Method Post -Headers $h -Body $body -TimeoutSec 120
$r | ConvertTo-Json -Depth 6
if (-not $r.ok -or -not $r.reply) { exit 1 }
