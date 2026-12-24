<#
Lists the monthly company bills ready for the gym to check (since 2026-12-24 a
person checks and issues every bill; question 35). Run every evening at 23:30.

    powershell -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\issue-corporate-bills.ps1

It issues nothing; the log shows which bills are waiting. Uses the project's
own Python (.venv), never the system one.
#>
param(
    [string]$LogDir = "C:\gymos\logs",
    [string]$ProjectDir = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "gymos-common.ps1")
$log = Join-Path $LogDir "corporate-bills.log"

try {
    $python = Get-ProjectPython -ProjectDir $ProjectDir
    Write-Log $log "Issuing corporate bills that are due"
    Push-Location $ProjectDir
    try {
        Invoke-Logged $log $python @("manage.py", "issue_corporate_bills")
    } finally {
        Pop-Location
    }
    Write-Log $log "Done"
    exit 0
} catch {
    Write-Log $log "CORPORATE BILLS FAILED: $($_.Exception.Message)"
    exit 1
}
