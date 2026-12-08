@echo off
title PC Agent AI - Fix Avvio LibreHardwareMonitor
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo Richiesta privilegi Amministratore per pulire i task di avvio di LibreHardwareMonitor...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo === Bonifica task automatici di LibreHardwareMonitor ===
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='SilentlyContinue'; $base='%~dp0'; $lhmExe=$null; $local=Join-Path $base 'tools\LibreHardwareMonitor\LibreHardwareMonitor.exe'; if(Test-Path $local){$lhmExe=$local} else { $wg=Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') -Filter 'LibreHardwareMonitor.exe' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1; if($wg){$lhmExe=$wg.FullName} }; if(-not $lhmExe){ foreach($n in @('LibreHardwareMonitor_Auto','PC_Agent_AI_LHM_AutoStart')){ $t=Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue; if($t -and $t.Actions){ $exe=$t.Actions[0].Execute.Trim([char]34); if(Test-Path $exe){$lhmExe=$exe; break} } } }; foreach($n in @('LibreHardwareMonitor_Auto','PC_Agent_AI_LHM_AutoStart')){ schtasks.exe /End /TN $n *> $null; schtasks.exe /Delete /TN $n /F *> $null; Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue }; taskkill.exe /IM LibreHardwareMonitor.exe /T /F *> $null; if($lhmExe -and (Test-Path $lhmExe)){ $act=New-ScheduledTaskAction -Execute $lhmExe -WorkingDirectory (Split-Path $lhmExe); $pri=New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Highest; $set=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew; Register-ScheduledTask -TaskName 'PC_Agent_AI_LHM_AutoStart' -Action $act -Principal $pri -Settings $set -Force | Out-Null; Write-Host ('Task ricreato on-demand (0 trigger) per: ' + $lhmExe) -ForegroundColor Green } else { Write-Host 'Task legacy rimossi. Eseguibile LibreHardwareMonitor non trovato automaticamente.' -ForegroundColor Yellow }; Get-ScheduledTask -TaskName '*LibreHardwareMonitor*','*PC_Agent_AI*' -ErrorAction SilentlyContinue | Select-Object TaskName,State,@{N='Triggers';E={$_.Triggers.Count}} | Format-Table -AutoSize"
echo.
pause
