@echo off
setlocal
chcp 65001 >nul
set "KIT=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%KIT%run.ps1" %*
exit /b %ERRORLEVEL%
