<#
.SYNOPSIS
  Start the A-share AI Research Workbench backend (FastAPI :8000) and frontend (Vite :5173) together.
#>
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$UvicornExe = Join-Path $BackendDir ".venv\Scripts\uvicorn.exe"

if (-not (Test-Path $UvicornExe)) {
    Write-Error "Backend virtualenv not found at $UvicornExe. Run: py -3.12 -m venv backend\.venv; backend\.venv\Scripts\pip install -e backend[dev]"
    exit 1
}

if (Test-Path "C:\Program Files\nodejs") {
    $env:PATH = "C:\Program Files\nodejs;$env:PATH"
}

function Stop-ProcessTree([System.Diagnostics.Process]$Proc) {
    if ($null -eq $Proc) { return }
    try {
        if (-not $Proc.HasExited) {
            & taskkill.exe /PID $Proc.Id /T /F 2>$null | Out-Null
        }
    } catch {
        # ignore already exited processes
    }
}

Write-Host "[Alpha·A] Starting FastAPI backend on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
$backendProc = Start-Process -FilePath $UvicornExe `
    -ArgumentList "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--reload" `
    -WorkingDirectory $BackendDir `
    -NoNewWindow -PassThru

Write-Host "[Alpha·A] Starting Vite frontend on http://127.0.0.1:5173 ..." -ForegroundColor Green
$frontendProc = Start-Process -FilePath "cmd.exe" `
    -ArgumentList "/c", "npm.cmd run dev -- --host 127.0.0.1 --port 5173" `
    -WorkingDirectory $FrontendDir `
    -NoNewWindow -PassThru

Write-Host "[Alpha·A] Workbench ready! Open http://127.0.0.1:5173 (Press Ctrl+C to stop both services)." -ForegroundColor Yellow

try {
    while (-not $backendProc.HasExited -and -not $frontendProc.HasExited) {
        Start-Sleep -Milliseconds 500
    }
    if ($backendProc.HasExited) {
        Write-Warning "[Alpha·A] Backend process exited early with code $($backendProc.ExitCode)."
    }
    if ($frontendProc.HasExited) {
        Write-Warning "[Alpha·A] Frontend process exited early with code $($frontendProc.ExitCode)."
    }
} finally {
    Write-Host "`n[Alpha·A] Stopping service process trees..." -ForegroundColor Yellow
    Stop-ProcessTree $frontendProc
    Stop-ProcessTree $backendProc
}
