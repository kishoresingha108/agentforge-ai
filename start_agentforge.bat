@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_agentforge.ps1"
if errorlevel 1 (
    echo AgentForge command did not complete successfully. Check the message above.
    exit /b 1
)
