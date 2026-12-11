@echo off
rem Microsoft Copilot Insights - installer and setup menu.
rem Double-click this file. It opens the setup menu in PowerShell.
title Microsoft Copilot Insights - Setup
rem Started from a PowerShell 7 window, Windows PowerShell would inherit modules it can't load.
set "PSModulePath="
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install\CopilotInsights.ps1" %*
if errorlevel 1 pause
