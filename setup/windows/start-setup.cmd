@echo off
REM ------------------------------------------------------------
REM Homelab Analysis Setup Launcher (CMD)
REM - No admin rights
REM - ExecutionPolicy only for this process
REM ------------------------------------------------------------

powershell.exe ^
  -NoLogo ^
  -NoProfile ^
  -ExecutionPolicy Bypass ^
  -Command "Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass; .\setup_analysis_package.ps1"

pause
