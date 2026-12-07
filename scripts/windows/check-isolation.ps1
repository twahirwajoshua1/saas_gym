<#
Proves what the gym's service account can and cannot reach. Run it AS that
account (the setup guide does this with a one-off scheduled task, step 7).

    powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\check-isolation.ps1

It only tries to READ. It never writes anywhere except its own report in the
gym log folder, and it never records names or contents of what it finds:
only "can read" or "cannot read" for each place.

Exit code 0 means every place in -MustNotRead was unreadable and every place
in -MustRead was readable. Exit code 1 means something needs fixing.
#>
param(
    [string[]]$MustNotRead = @(
        "C:\apps\lv_design_engine",
        "C:\LV-Data",
        "C:\ProgramData\cloudflared",
        "C:\ProgramData\cloudflared\token"
    ),
    [string[]]$MustRead = @(
        "C:\gymos\app\manage.py",
        "C:\gymos\app\.env",
        "C:\gymos\app\.venv\Scripts\python.exe",
        "C:\Program Files\PostgreSQL\16\bin\pg_dump.exe"
    ),
    [string]$Report = "C:\gymos\logs\isolation-check.txt",
    [string]$AppDir = "C:\gymos\app"
)

function Test-CanRead {
    # True if this account can open the place for reading. Reads nothing into
    # the report: the answer is only true or false.
    param([string]$Path)
    try {
        if (Test-Path -LiteralPath $Path -PathType Container -ErrorAction Stop) {
            $null = Get-ChildItem -LiteralPath $Path -Force -ErrorAction Stop | Select-Object -First 1
            return $true
        }
        $stream = [System.IO.File]::OpenRead($Path)
        $stream.Dispose()
        return $true
    } catch {
        return $false
    }
}

# The app's own Python is a small launcher that runs the system Python it was
# made from; that one must be readable too. Its folder is in pyvenv.cfg.
$venvConfig = Join-Path (Join-Path $AppDir ".venv") "pyvenv.cfg"
if (Test-Path -LiteralPath $venvConfig -ErrorAction SilentlyContinue) {
    $homeLine = Select-String -LiteralPath $venvConfig -Pattern '^\s*home\s*=\s*(.+?)\s*$' | Select-Object -First 1
    if ($homeLine) {
        $basePython = Join-Path $homeLine.Matches[0].Groups[1].Value "python.exe"
        $MustRead += $basePython
    }
}

$who = "{0}\{1}" -f [Environment]::UserDomainName, [Environment]::UserName
$lines = @("Isolation check, {0}, running as {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $who, "")
$ok = $true

foreach ($place in $MustNotRead) {
    if (-not (Test-Path -LiteralPath $place -ErrorAction SilentlyContinue)) {
        # Missing, or so locked that even its existence is hidden: either way unreachable.
        $lines += "  cannot read   $place   (good)"
    } elseif (Test-CanRead $place) {
        $lines += "  CAN READ      $place   <-- MUST BE FIXED"
        $ok = $false
    } else {
        $lines += "  cannot read   $place   (good)"
    }
}
$lines += ""
foreach ($place in $MustRead) {
    if (Test-CanRead $place) {
        $lines += "  can read      $place   (needed, good)"
    } else {
        $lines += "  CANNOT READ   $place   <-- the app needs this"
        $ok = $false
    }
}
$lines += ""
if ($ok) { $lines += "RESULT: OK" } else { $lines += "RESULT: NOT OK, see the lines marked <--" }

Set-Content -Path $Report -Value $lines -Encoding UTF8
if ($ok) { exit 0 } else { exit 1 }
