<#
Makes a backup of the database on the Windows test server.

    powershell -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\backup.ps1

Writes one file per run, named with the date and time, checks the file can be
read, and only then deletes backups older than -KeepDays (14 by default). If
the backup fails, nothing old is deleted. Schedule it every night with Task
Scheduler (docs\WINDOWS_SERVER_SETUP.md, step 9) and copy the folder to a
second place: a backup kept only on the same machine is lost with it.

Uses DATABASE_URL from the project's .env file.
#>
param(
    [string]$BackupDir = "C:\gymos\backups",
    [int]$KeepDays = 14,
    [string]$PgBin = "C:\Program Files\PostgreSQL\16\bin",
    [string]$LogDir = "C:\gymos\logs",
    [string]$ProjectDir = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "gymos-common.ps1")
$log = Join-Path $LogDir "backup.log"

try {
    $db = Get-GymosDatabase -ProjectDir $ProjectDir
    $pgDump = Get-Tool -Folder $PgBin -Name "pg_dump"
    $pgRestore = Get-Tool -Folder $PgBin -Name "pg_restore"
    New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

    $file = Join-Path $BackupDir ("gymos-{0}.dump" -f (Get-Date -Format "yyyy-MM-dd-HHmmss"))
    $partial = "$file.partial"
    Write-Log $log "Backing up database '$($db.Database)' to $file"

    Set-PgEnvironment -Db $db
    try {
        # Custom format: compressed, and restores tables, rules and functions together.
        Invoke-Logged $log $pgDump @("--format=custom", "--no-password", "--file=$partial")
        Move-Item -Path $partial -Destination $file

        # A backup that cannot be read is worse than none: check it lists its
        # contents. The list itself is long and not kept.
        & $pgRestore --list $file | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "The new backup cannot be read back: $file" }
    } finally {
        Clear-PgEnvironment
    }

    # Only now, with a good new backup in hand, throw away the old ones.
    $cutoff = (Get-Date).AddDays(-$KeepDays)
    Get-ChildItem -Path $BackupDir -Filter "gymos-*.dump" |
        Where-Object { $_.LastWriteTime -lt $cutoff } |
        ForEach-Object {
            Write-Log $log "Deleting old backup $($_.Name)"
            Remove-Item -Path $_.FullName
        }
    # Half-written files left by a run that was cut off.
    Get-ChildItem -Path $BackupDir -Filter "gymos-*.dump.partial" |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-1) } |
        Remove-Item

    $size = "{0:N1} MB" -f ((Get-Item $file).Length / 1MB)
    Write-Log $log "Backup written: $file ($size)"
    exit 0
} catch {
    Write-Log $log "BACKUP FAILED: $($_.Exception.Message)"
    if ($partial -and (Test-Path $partial)) { Remove-Item -Path $partial }
    exit 1
}
