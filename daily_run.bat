@echo off
rem Daily pipeline run for the Windows scheduled task "ytauto-daily" (see README, "Scheduling").
rem Runs from this folder so config, .env and db are found, and appends everything it prints to db\run_log.txt
rem (git-ignored), since a scheduled task has no window to read.
cd /d "%~dp0"
echo ===== %date% %time% >> db\run_log.txt
.venv\Scripts\python.exe -m ytauto run >> db\run_log.txt 2>&1
echo exit code %errorlevel% >> db\run_log.txt
