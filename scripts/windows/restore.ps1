<#
Restores a backup into a NEW, EMPTY database. Never over the live one.

Make the empty database first, as the postgres superuser (it asks for the
postgres password), owned by gymos_owner:

    & "C:\Program Files\PostgreSQL\16\bin\createdb.exe" -h 127.0.0.1 -U postgres -O gymos_owner -E UTF8 -T template0 gymos_restored

Then restore into it, as gymos_owner (the user and password in .env):

    & C:\gymos\tools\pwsh\pwsh.exe -NoProfile -File C:\gymos\app\scripts\windows\restore.ps1 `
        -BackupFile C:\gymos\backups\gymos-2026-12-07-021500.dump -TargetDatabase gymos_restored

It refuses the live database and any database that already has tables.

A locked copy from the second place (name.dump.enc) is unlocked first, with
BACKUP_PASSPHRASE from .env; on a new server, put the written-down passphrase
there before restoring. The unlocked file is deleted afterwards.

The restricted role the web application uses (gymos_app) belongs to the
database server, not to one database, so it is not inside a backup. The
one-time setup (scripts\windows\create-database.sql) made it; this script
only checks that the user in .env can use it.

After checking the restored copy, point DATABASE_URL in .env at it and
restart the service.
#>
param(
    [Parameter(Mandatory = $true)][string]$BackupFile,
    [Parameter(Mandatory = $true)][string]$TargetDatabase,
    [string]$PgBin = "C:\Program Files\PostgreSQL\16\bin",
    [string]$ProjectDir = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "gymos-common.ps1")

$unlocked = $null
try {
    if (-not (Test-Path $BackupFile)) { throw "No such backup file: $BackupFile" }
    if ($BackupFile.EndsWith(".enc")) {
        $python = Get-ProjectPython -ProjectDir $ProjectDir
        $unlocked = Join-Path ([System.IO.Path]::GetTempPath()) ("gymos-unlocked-{0}.dump" -f [guid]::NewGuid())
        Write-Output "Unlocking $BackupFile ..."
        Invoke-Logged "" $python @((Join-Path $ProjectDir "manage.py"), "backup_file", "unlock", $BackupFile, $unlocked)
        $BackupFile = $unlocked
    }
    $db = Get-GymosDatabase -ProjectDir $ProjectDir
    if ($TargetDatabase -eq $db.Database) {
        throw "'$TargetDatabase' is the live database in .env. Restore into a new one."
    }
    $psql = Get-Tool -Folder $PgBin -Name "psql"
    $pgRestore = Get-Tool -Folder $PgBin -Name "pg_restore"

    Set-PgEnvironment -Db $db -Database $TargetDatabase
    try {
        $existing = (& $psql -At -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
        if ($LASTEXITCODE -ne 0) {
            throw "Cannot open database '$TargetDatabase'. Create it first, as postgres, owned by gymos_owner (see the top of this script)."
        }
        if ("$existing".Trim() -ne "0") {
            throw "The target database is not empty ($existing tables). Nothing was changed."
        }

        # Check, rather than create: only a superuser may create roles, and the
        # user in .env deliberately is not one.
        $role = @'
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gymos_app') THEN
        RAISE EXCEPTION 'The gymos_app role does not exist on this server. Run scripts\windows\create-database.sql as postgres first.';
    END IF;
    IF NOT pg_has_role(current_user, 'gymos_app', 'MEMBER') THEN
        RAISE EXCEPTION 'User % cannot use the gymos_app role. As postgres: GRANT gymos_app TO % WITH ADMIN OPTION;', current_user, current_user;
    END IF;
END
$$;
'@
        $role | & $psql -v ON_ERROR_STOP=1 -q
        if ($LASTEXITCODE -ne 0) { throw "The database user in .env cannot use the gymos_app role (see the message above)." }

        Write-Output "Restoring $BackupFile into $TargetDatabase ..."
        Invoke-Logged "" $pgRestore @("--no-owner", "--exit-on-error", "--dbname=$TargetDatabase", $BackupFile)

        Write-Output "Restored. Compare these with what you expect:"
        $checks = @'
SELECT 'gyms: ' || count(*) FROM gyms_gym;
SELECT 'members: ' || count(*) FROM members_member;
SELECT 'payments: ' || count(*) FROM billing_payment;
SELECT 'protected tables: ' || count(*) FROM pg_class WHERE relrowsecurity;
SELECT 'permanent-record rules: ' || count(*) FROM pg_trigger WHERE tgname IN ('no_change', 'audit_entries_no_change');
'@
        $checks | & $psql -At
    } finally {
        Clear-PgEnvironment
    }
    exit 0
} catch {
    Write-Output "RESTORE STOPPED: $($_.Exception.Message)"
    exit 1
} finally {
    if ($unlocked -and (Test-Path $unlocked)) { Remove-Item -Path $unlocked }
}
