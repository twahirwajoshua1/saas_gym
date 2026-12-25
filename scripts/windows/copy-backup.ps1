<#
Locks the backups with the backup passphrase and copies them to a second place
(decisions 0053 and 0076), so one failed disk, fire or theft cannot take the
data and its backups together, and a lost copy cannot be read by anybody.

    powershell -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\copy-backup.ps1 -Destination "\\backup-server\gymos"

-Destination is the second place: a shared folder on another machine, or an
external disk. WHERE it is has not been decided yet; it must be inside Rwanda
(law 058/2021, article 50). The script refuses a folder on the same disk as
the backups, because that is not a second place.

Run it after backup.ps1 each night (Task Scheduler). It copies the newest
nightly backup and the weekly and monthly ones, each LOCKED (AES-256) with
BACKUP_PASSPHRASE from .env, as name.dump.enc. Every locked copy is opened
again and compared with the original before it counts. Only then are old
copies at the destination deleted: nightly ones after -KeepDays (30), weekly
after -KeepWeeks (8), monthly after -KeepMonths (12). If anything fails,
nothing is deleted, the run is logged as failed and the team is emailed.

The passphrase must ALSO be written down and kept away from the server: if
the server is lost, it is the only way to open these copies. To restore one,
give its .enc file to restore.ps1; it unlocks it first.
#>
param(
    [Parameter(Mandatory = $true)][string]$Destination,
    [string]$BackupDir = "C:\gymos\backups",
    [int]$KeepDays = 30,
    [int]$KeepWeeks = 8,
    [int]$KeepMonths = 12,
    [string]$LogDir = "C:\gymos\logs",
    [string]$ProjectDir = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "gymos-common.ps1")
$log = Join-Path $LogDir "copy-backup.log"

try {
    $python = Get-ProjectPython -ProjectDir $ProjectDir
    $manage = Join-Path $ProjectDir "manage.py"

    $newest = Get-ChildItem -Path $BackupDir -Filter "gymos-*.dump" |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $newest) { throw "No backup found in $BackupDir. Run backup.ps1 first." }

    # A second place on the same disk dies with the first.
    $sourceRoot = [System.IO.Path]::GetPathRoot((Resolve-Path $BackupDir).Path)
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $destRoot = [System.IO.Path]::GetPathRoot((Resolve-Path $Destination).Path)
    if ($sourceRoot -eq $destRoot -and -not $Destination.StartsWith("\\")) {
        throw "The destination $Destination is on the same disk ($sourceRoot) as the backups. Choose another machine or disk."
    }

    # (file to copy, folder at the destination)
    $toCopy = @(@{ File = $newest; Folder = $Destination })
    foreach ($kind in "weekly", "monthly") {
        $here = Join-Path $BackupDir $kind
        if (Test-Path $here) {
            foreach ($file in Get-ChildItem -Path $here -Filter "gymos-*.dump") {
                $toCopy += @{ File = $file; Folder = (Join-Path $Destination $kind) }
            }
        }
    }

    $copied = 0
    foreach ($item in $toCopy) {
        New-Item -ItemType Directory -Force -Path $item.Folder | Out-Null
        $target = Join-Path $item.Folder ($item.File.Name + ".enc")
        if (Test-Path $target) { continue }
        Write-Log $log "Locking $($item.File.Name) into $($item.Folder)"
        # Locks, then opens the locked copy again and compares it with the original.
        Invoke-Logged $log $python @($manage, "backup_file", "lock", $item.File.FullName, $target)
        (Get-Item $target).LastWriteTime = $item.File.LastWriteTime
        $copied += 1
    }

    # Only now, with every locked copy checked, remove old copies at the destination.
    $rules = @(
        @{ Folder = $Destination; Cutoff = (Get-Date).AddDays(-$KeepDays) },
        @{ Folder = (Join-Path $Destination "weekly"); Cutoff = (Get-Date).AddDays(-7 * $KeepWeeks) },
        @{ Folder = (Join-Path $Destination "monthly"); Cutoff = (Get-Date).AddMonths(-$KeepMonths) }
    )
    foreach ($rule in $rules) {
        if (-not (Test-Path $rule.Folder)) { continue }
        Get-ChildItem -Path $rule.Folder -Filter "gymos-*.dump*" -File |
            Where-Object { $_.LastWriteTime -lt $rule.Cutoff } |
            ForEach-Object {
                Write-Log $log "Deleting old copy $($_.Name)"
                Remove-Item -Path $_.FullName
            }
    }
    $done = "Locked copies in place at $Destination ($copied new, newest $($newest.Name))."
    Write-Log $log $done
    Save-Result -ProjectDir $ProjectDir -LogFile $log -Arguments @("record_backup", "--step", "copy", "--ok", $done)
    exit 0
} catch {
    $message = "COPY FAILED: $($_.Exception.Message)"
    Write-Log $log $message
    Save-Result -ProjectDir $ProjectDir -LogFile $log -Arguments @("record_backup", "--step", "copy", "--failed", $message)
    exit 1
}
