@echo off
setlocal
title Stop Novabot
cd /d "%~dp0"

echo Stopping Novabot in "%~dp0" ...

powershell -NoLogo -NoProfile -NonInteractive -Command ^
  "$me=$PID; $root=[Regex]::Escape(('%~dp0').TrimEnd('\')); $pids=@(Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $me -and $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match $root -and ($_.CommandLine -match 'uvicorn[ ]+app\.main' -or $_.CommandLine -match 'app\.main' -or $_.CommandLine -match 'desktop\.py') } | Select-Object -ExpandProperty ProcessId); foreach ($p in $pids) { taskkill /T /F /PID $p 2>$null | Out-Null }"

ping -n 2 127.0.0.1 >nul

powershell -NoLogo -NoProfile -NonInteractive -Command ^
  "$me=$PID; $root=[Regex]::Escape(('%~dp0').TrimEnd('\')); $left=@(Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $me -and $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match $root -and ($_.CommandLine -match 'uvicorn[ ]+app\.main' -or $_.CommandLine -match 'app\.main' -or $_.CommandLine -match 'desktop\.py') }); if ($left.Count -gt 0) { $left | ForEach-Object { taskkill /T /F /PID $_.ProcessId 2>$null | Out-Null }; exit 1 }"

if errorlevel 1 (
    echo Some Novabot processes in this folder were still running and were killed.
) else (
    echo Novabot stopped.
)
exit /b 0
