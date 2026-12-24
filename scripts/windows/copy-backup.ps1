<#
Copies the newest database backup to a second place (decision 0053, question 9),
so one failed disk cannot take the data and its backups together.

    powershell -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\copy-backup.ps1 -Destination "\\backup-server\gymos"

-Destination is the second place: a shared folder on another machine, or an
external disk. WHERE it is has not been decided yet; it must be inside Rwanda
(law 058/2021, article 50). The script refuses a folder on the same disk as
the backups, because that is not a second place.

Run it after backup.ps1 each night (Task Scheduler). It copies the newest
backup, checks the copy is identical (SHA-256), and only then deletes copies
older than -KeepDays (30 by default) at the destination. If anything fails,
nothing is deleted and the run is logged as failed.
#>
param(
    [Parameter(Mandatory = $true)][string]$Destination,
    [string]$BackupDir = "C:\gymos\backups",
    [int]$KeepDays = 30,
    [string]$LogDir = "C:\gymos\logs"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "gymos-common.ps1")
$log = Join-Path $LogDir "copy-backup.log"
$partial = $null

try {
    $source = Get-ChildItem -Path $BackupDir -Filter "gymos-*.dump" |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $source) { throw "No backup found in $BackupDir. Run backup.ps1 first." }

    # A second place on the same disk dies with the first.
    $sourceRoot = [System.IO.Path]::GetPathRoot((Resolve-Path $BackupDir).Path)
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $destRoot = [System.IO.Path]::GetPathRoot((Resolve-Path $Destination).Path)
    if ($sourceRoot -eq $destRoot -and -not $Destination.StartsWith("\\")) {
        throw "The destination $Destination is on the same disk ($sourceRoot) as the backups. Choose another machine or disk."
    }

    $target = Join-Path $Destination $source.Name
    if (Test-Path $target) {
        Write-Log $log "Already copied: $($source.Name)"
    } else {
        $partial = "$target.partial"
        Write-Log $log "Copying $($source.Name) to $Destination"
        Copy-Item -Path $source.FullName -Destination $partial
        $want = (Get-FileHash -Algorithm SHA256 -Path $source.FullName).Hash
        $got = (Get-FileHash -Algorithm SHA256 -Path $partial).Hash
        if ($want -ne $got) { throw "The copy is not identical to the backup ($($source.Name))." }
        Move-Item -Path $partial -Destination $target
        $partial = $null
    }

    # Only now, with a checked copy in place, remove old copies at the destination.
    $cutoff = (Get-Date).AddDays(-$KeepDays)
    Get-ChildItem -Path $Destination -Filter "gymos-*.dump" |
        Where-Object { $_.LastWriteTime -lt $cutoff } |
        ForEach-Object {
            Write-Log $log "Deleting old copy $($_.Name)"
            Remove-Item -Path $_.FullName
        }
    Write-Log $log "Second copy in place: $target"
    exit 0
} catch {
    Write-Log $log "COPY FAILED: $($_.Exception.Message)"
    if ($partial -and (Test-Path $partial)) { Remove-Item -Path $partial }
    exit 1
}
