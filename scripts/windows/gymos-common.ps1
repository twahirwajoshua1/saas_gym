# Shared by the Windows scripts in this folder. Not run on its own.
#
# Works in Windows PowerShell 5.1, which Windows Server 2022 comes with.
# Reads the database address from the project's .env file, and runs programs
# with their own full path: nothing here uses or changes the system PATH.

function Write-Log {
    param([string]$LogFile, [string]$Message)
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Output $line
    if ($LogFile) {
        $folder = Split-Path -Parent $LogFile
        if ($folder -and -not (Test-Path $folder)) {
            New-Item -ItemType Directory -Force -Path $folder | Out-Null
        }
        Add-Content -Path $LogFile -Value $line -Encoding UTF8
    }
}

function Get-GymosDatabase {
    # The parts of DATABASE_URL, from the environment or the project's .env.
    param([string]$ProjectDir)
    $url = $env:DATABASE_URL
    if (-not $url) {
        $envFile = Join-Path $ProjectDir ".env"
        if (-not (Test-Path $envFile)) {
            throw "No DATABASE_URL: $envFile does not exist."
        }
        foreach ($line in Get-Content -Path $envFile -Encoding UTF8) {
            if ($line -match '^\s*DATABASE_URL\s*=\s*(.+?)\s*$') {
                $url = $Matches[1].Trim('"').Trim("'")
            }
        }
    }
    if (-not $url) { throw "DATABASE_URL is not set in .env." }

    $uri = [System.Uri]$url
    $user, $password = $uri.UserInfo -split ':', 2
    $port = $uri.Port
    if ($port -lt 1) { $port = 5432 }
    return [pscustomobject]@{
        Host     = $uri.Host
        Port     = $port
        User     = [System.Uri]::UnescapeDataString($user)
        Password = [System.Uri]::UnescapeDataString([string]$password)
        Database = $uri.AbsolutePath.TrimStart('/')
    }
}

function Set-PgEnvironment {
    # For this script's own process only, so the password never appears on a
    # command line (which other programs on the machine can read).
    param($Db, [string]$Database)
    $env:PGHOST = $Db.Host
    $env:PGPORT = [string]$Db.Port
    $env:PGUSER = $Db.User
    $env:PGPASSWORD = $Db.Password
    if ($Database) { $env:PGDATABASE = $Database } else { $env:PGDATABASE = $Db.Database }
}

function Clear-PgEnvironment {
    foreach ($name in "PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE") {
        Remove-Item -Path "Env:$name" -ErrorAction SilentlyContinue
    }
}

function Get-Tool {
    # A PostgreSQL program by its full path, so the right version is used.
    param([string]$Folder, [string]$Name)
    foreach ($candidate in @((Join-Path $Folder "$Name.exe"), (Join-Path $Folder $Name))) {
        if (Test-Path $candidate) { return $candidate }
    }
    throw "Cannot find $Name in $Folder. Is PostgreSQL 16 installed there?"
}

function Invoke-Logged {
    # Runs a program, copies everything it prints into the log, and stops the
    # script if it fails.
    param([string]$LogFile, [string]$Program, [string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Program @Arguments 2>&1 | ForEach-Object { Write-Log -LogFile $LogFile -Message ("    " + "$_") }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0) {
        throw ("{0} failed (exit code {1})." -f (Split-Path -Leaf $Program), $code)
    }
}

function Get-ProjectPython {
    # The project's own Python, inside its virtual environment.
    param([string]$ProjectDir)
    $windows = Join-Path (Join-Path $ProjectDir ".venv") "Scripts\python.exe"
    $other = Join-Path (Join-Path (Join-Path $ProjectDir ".venv") "bin") "python"
    if (Test-Path $windows) { return $windows }
    if (Test-Path $other) { return $other }
    throw "No virtual environment in $ProjectDir\.venv. Create it with the project's Python first."
}

function Save-Result {
    # Tells Gym OS how a script went (python manage.py ...), so the platform pages show
    # it and a failure is emailed. A problem here is logged and never hides the real one.
    param([string]$ProjectDir, [string]$LogFile, [string[]]$Arguments)
    try {
        $python = Get-ProjectPython -ProjectDir $ProjectDir
        & $python (Join-Path $ProjectDir "manage.py") @Arguments | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Log $LogFile "Could not record the result in Gym OS (exit code $LASTEXITCODE)."
        }
    } catch {
        Write-Log $LogFile "Could not record the result in Gym OS: $($_.Exception.Message)"
    }
}
