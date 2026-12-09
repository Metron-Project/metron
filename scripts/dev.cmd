@echo off
rem Runs dev.ps1 without needing to change the PowerShell execution policy.
rem Usage: scripts\dev.cmd setup [-Restore PATH]   or   scripts\dev.cmd reset [-Restore PATH] [-Yes]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0dev.ps1" %*
exit /b %ERRORLEVEL%
