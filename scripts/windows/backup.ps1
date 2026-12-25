<#
Makes a backup of the database on the Windows test server.

    powershell -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\backup.ps1

Writes one file per run, named with the date and time, checks the file can be
read, and only then deletes old ones. It keeps (decision 0076):

    the last -KeepDays nightly backups (14)           in C:\gymos\backups
    one a week for -KeepWeeks weeks (8)               in C:\gymos\backups\weekly
    one a month for -KeepMonths months (12)           in C:\gymos\backups\monthly

so a mistake noticed weeks later can still be undone. If the backup fails,
nothing old is deleted and the platform team is emailed. Schedule it every
night with Task Scheduler, then copy-backup.ps1 to lock a copy and send it to a
second place: a backup kept only on the same machine is lost with it.

Uses DATABASE_URL from the project's .env file.
#>
param(
    [string]$BackupDir = "C:\gymos\backups",
    [int]$KeepDays = 14,
    [int]$KeepWeeks = 8,
    [int]$KeepMonths = 12,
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

    # One copy a week (named by the Monday) and one a month, kept longer.
    $today = (Get-Date).Date
    $monday = $today.AddDays(-(([int]$today.DayOfWeek + 6) % 7))
    $longer = @(
        @{ Folder = "weekly"; Name = "gymos-week-of-{0}.dump" -f $monday.ToString("yyyy-MM-dd"); Cutoff = $today.AddDays(-7 * $KeepWeeks) },
        @{ Folder = "monthly"; Name = "gymos-month-{0}.dump" -f $today.ToString("yyyy-MM"); Cutoff = $today.AddMonths(-$KeepMonths) }
    )
    foreach ($keep in $longer) {
        $folder = Join-Path $BackupDir $keep.Folder
        New-Item -ItemType Directory -Force -Path $folder | Out-Null
        $target = Join-Path $folder $keep.Name
        if (-not (Test-Path $target)) {
            Copy-Item -Path $file -Destination "$target.partial"
            Move-Item -Path "$target.partial" -Destination $target
            Write-Log $log "Kept a $($keep.Folder) copy: $($keep.Name)"
        }
        Get-ChildItem -Path $folder -Filter "gymos-*.dump" |
            Where-Object { $_.LastWriteTime -lt $keep.Cutoff } |
            ForEach-Object {
                Write-Log $log "Deleting old $($keep.Folder) copy $($_.Name)"
                Remove-Item -Path $_.FullName
            }
    }

    $size = "{0:N1} MB" -f ((Get-Item $file).Length / 1MB)
    $done = "Backup written: $(Split-Path -Leaf $file) ($size)"
    Write-Log $log $done
    Save-Result -ProjectDir $ProjectDir -LogFile $log -Arguments @("record_backup", "--step", "backup", "--ok", $done)
    exit 0
} catch {
    $message = "BACKUP FAILED: $($_.Exception.Message)"
    Write-Log $log $message
    if ($partial -and (Test-Path $partial)) { Remove-Item -Path $partial }
    Save-Result -ProjectDir $ProjectDir -LogFile $log -Arguments @("record_backup", "--step", "backup", "--failed", $message)
    exit 1
}
