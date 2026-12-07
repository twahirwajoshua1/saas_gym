<#
Issues the monthly corporate bills that are due. Run every evening at 23:30.

    powershell -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\issue-corporate-bills.ps1

On the last day of a month it issues that month's bills; any day after, it
catches up on bills not issued yet. Running it twice does no harm: a bill is
issued once. Uses the project's own Python (.venv), never the system one.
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
