<#
Proves the newest backup can really be restored (decision 0074). Run it once a
week with Task Scheduler, after the nightly backup:

    powershell -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\restore-test.ps1

It restores the newest backup into a SPARE database (never the live one),
counts what came back, compares it with the live database, and writes the
result where the platform's nightly page shows it. The spare database is made
once, as the postgres superuser:

    & "C:\Program Files\PostgreSQL\16\bin\createdb.exe" -h 127.0.0.1 -U postgres -O gymos_owner -E UTF8 -T template0 gymos_restore_test

Its contents are replaced every week; nothing else is touched.
#>
param(
    [string]$BackupDir = "C:\gymos\backups",
    [string]$SpareDatabase = "gymos_restore_test",
    [string]$PgBin = "C:\Program Files\PostgreSQL\16\bin",
    [string]$LogDir = "C:\gymos\logs",
    [string]$ProjectDir = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "gymos-common.ps1")
$log = Join-Path $LogDir "restore-test.log"
$python = Get-ProjectPython -ProjectDir $ProjectDir
$manage = Join-Path $ProjectDir "manage.py"

function Count-In {
    param($Db, [string]$Database, [string]$Sql)
    Set-PgEnvironment -Db $Db -Database $Database
    try { return (& $psql -At -c $Sql).Trim() } finally { Clear-PgEnvironment }
}

try {
    $db = Get-GymosDatabase -ProjectDir $ProjectDir
    if ($SpareDatabase -eq $db.Database) { throw "The spare database must not be the live one." }
    $psql = Get-Tool -Folder $PgBin -Name "psql"
    $pgRestore = Get-Tool -Folder $PgBin -Name "pg_restore"
    $newest = Get-ChildItem -Path $BackupDir -Filter "gymos-*.dump" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $newest) { throw "No backup in $BackupDir." }
    $age = (Get-Date) - $newest.LastWriteTime
    Write-Log $log "Restoring $($newest.Name) ($([int]$age.TotalHours) hours old) into $SpareDatabase"

    Set-PgEnvironment -Db $db -Database $SpareDatabase
    try {
        Invoke-Logged $log $pgRestore @("--clean", "--if-exists", "--no-owner", "--no-password", "--dbname=$SpareDatabase", $newest.FullName)
    } finally { Clear-PgEnvironment }

    $sql = "SELECT (SELECT count(*) FROM pg_tables WHERE schemaname='public') || ' tables, ' || (SELECT count(*) FROM members_member) || ' members, ' || (SELECT count(*) FROM billing_payment) || ' payments'"
    $restored = Count-In -Db $db -Database $SpareDatabase -Sql $sql
    $live = Count-In -Db $db -Database $db.Database -Sql $sql
    $tables = [int]($restored -split ' ')[0]
    if ($tables -lt 50) { throw "Only $tables tables came back: the backup is incomplete." }
    $summary = "Restored $($newest.Name): $restored (live now: $live)."
    Write-Log $log $summary
    & $python $manage record_restore_test --ok $summary
}
catch {
    $message = "Restore test failed: $($_.Exception.Message)"
    Write-Log $log $message
    try { & $python $manage record_restore_test --failed $message } catch {}
    exit 1
}
