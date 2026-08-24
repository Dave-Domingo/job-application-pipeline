# Job Pipeline — start both servers
# Double-click this file or run: powershell -ExecutionPolicy Bypass -File start.ps1

$env:PATH = "C:\Program Files\nodejs;" + $env:PATH
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "Starting Job Pipeline..." -ForegroundColor Cyan

# Backend
Start-Process powershell -ArgumentList "-NoExit", "-Command",
    "cd '$root'; Write-Host 'Backend starting on http://localhost:8000' -ForegroundColor Green; uv run uvicorn api.main:app --reload --port 8000"

# Frontend
Start-Process powershell -ArgumentList "-NoExit", "-Command",
    "cd '$root\frontend'; Write-Host 'Frontend starting on http://localhost:5173' -ForegroundColor Green; & 'C:\Program Files\nodejs\npm.cmd' run dev"

# Give servers a moment then open the browser
Start-Sleep -Seconds 3
Start-Process "http://localhost:5173"

Write-Host "Both servers launched. Opening http://localhost:5173" -ForegroundColor Cyan
