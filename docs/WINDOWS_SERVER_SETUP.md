# Running Gym Business OS on the shared Windows server

This sets the gym app up for about 20 testers on the Windows Server 2022
machine that already runs **LV Design** in production. Testers use real gym
data, so it is set up as a small production system: no debug mode, no demo
logins, its own locked-down Windows account, its own database owner, nightly
backups, and Cloudflare Access in front.

## Never touch

Nothing in this guide reads, changes, stops or restarts any of these. If a
step ever seems to need one of them, stop and ask.

| Never touch | Why |
|---|---|
| Service `LVDesignEngine` | LV Design, in production |
| Service `Cloudflared` | The tunnel both apps use |
| Port `8000` | LV Design's |
| `C:\apps\lv_design_engine` | LV Design's code |
| `C:\LV-Data` | LV Design's live data |
| `C:\ProgramData\cloudflared` | The tunnel's secret token |
| The existing Cloudflare public hostname (to `localhost:8000`) | LV Design's address |
| The system `PATH` | Shared by everything on the machine |
| The system Python (3.12.10) | Only used to create the gym app's own copy |

Two exceptions, both marked clearly where they come up: step 11 *tries* to
read LV Design's folders as the gym account, to prove it cannot; and if that
proof fails, the fix (an extra "deny" line for the gym account only) is your
decision, not part of the normal steps. Step 16 reads LV Design's service
status, without changing it.

## What you end up with

| Thing | Where |
|---|---|
| The gym app's code and its own Python | `C:\gymos\app` |
| Logs | `C:\gymos\logs` |
| Database backups (personal data) | `C:\gymos\backups` |
| Downloads and checks | `C:\gymos\tools` |
| The Windows account the app runs as | `gymos-svc` (limited, not an administrator) |
| The app, on this machine only | `http://127.0.0.1:8100` |
| The app, for testers | `https://gymtest.<domain>`, behind Cloudflare Access |
| The database | PostgreSQL 16 on this machine only, port 5432 |
| Database user the app runs as | `gymos_owner` (not a superuser) |
| The Windows service | `GymOSTest`, automatic start, below-normal priority |

Run every command in **Windows PowerShell (5.1, the one Windows comes with),
opened as Administrator**. Wherever you see `<domain>`, put your real domain.

**Restarts.** If an installer asks to restart the machine, **do it outside
working hours**. LV Design starts again by itself (its service is Automatic),
but its users would lose a few minutes. Nothing in this guide needs a restart
immediately.

---

## 1. Check the ports, a pending restart, and the free memory

```powershell
Get-NetTCPConnection -LocalPort 8100,5432 -ErrorAction SilentlyContinue
netsh int ipv4 show excludedportrange protocol=tcp
```

- The first must print **nothing**. A line means something already uses that port.
- In the second, **8100 and 5432 must not fall inside any listed range.**
  Windows reserves those ranges for itself and refuses to let programs use them.

If either is taken, pick another number outside every range (for example 8150,
or 5500 for the database) and use it everywhere this guide says 8100 or 5432.

```powershell
$pending = (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending") -or (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired")
"Restart already waiting: $pending"
"{0:N0} MB free" -f ((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1KB)
```

If a restart is already waiting, it is from something else (usually Windows
updates). Do it outside working hours before starting. Write down the free
memory: you will compare it at the end.

---

## 2. The gym app's own Windows account

The app runs as this account, never as LocalSystem. It is not an
administrator and will only be given the gym folders.

```powershell
$bytes = New-Object byte[] 24
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$svcPassword = "Gy1-" + [Convert]::ToBase64String($bytes)
$svcPassword
```

**Copy that password into your password manager now.** nssm and Task Scheduler
need it in steps 11 to 13. (If you open a new PowerShell window later, set it
again with `$svcPassword = Read-Host "gymos-svc password"`.)

```powershell
New-LocalUser -Name "gymos-svc" -Password (ConvertTo-SecureString $svcPassword -AsPlainText -Force) `
    -FullName "Gym Business OS service" `
    -Description "Runs the gym test app only. No access to LV Design." `
    -PasswordNeverExpires -UserMayNotChangePassword -AccountNeverExpires
```

---

## 3. The folders, readable only by administrators, Windows and the gym account

Folders made at the top of `C:\` normally let **every account on the machine**
read them. These do not: inheritance from `C:\` is cut, and only
Administrators, SYSTEM and `gymos-svc` are given access. `gymos-svc` may read
the code and write only logs and backups.

```powershell
New-Item -ItemType Directory -Force -Path C:\gymos\app, C:\gymos\logs, C:\gymos\backups, C:\gymos\tools | Out-Null

# *S-1-5-32-544 is Administrators and *S-1-5-18 is SYSTEM, by their fixed IDs.
icacls C:\gymos /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F"
icacls C:\gymos\app     /grant "gymos-svc:(OI)(CI)RX"
icacls C:\gymos\tools   /grant "gymos-svc:(OI)(CI)RX"
icacls C:\gymos\logs    /grant "gymos-svc:(OI)(CI)M"
icacls C:\gymos\backups /grant "gymos-svc:(OI)(CI)M"

icacls C:\gymos\app
icacls C:\gymos\backups
```

The last two must list only `BUILTIN\Administrators`, `NT AUTHORITY\SYSTEM` and
`gymos-svc`. Nothing called `Users` or `Authenticated Users`.

---

## 4. Put the code in `C:\gymos\app`

Git is installed on the server:

```powershell
git clone https://github.com/twahirwajoshua1/saas_gym.git C:\gymos\app
Test-Path C:\gymos\app\manage.py
```

The last line must say `True`. (It asks you to sign in to GitHub if the
repository is private.)

---

## 5. PostgreSQL 16, for this machine only

### 5a. Download and install

Download the PostgreSQL **16.x** installer for **Windows x86-64** from
<https://www.enterprisedb.com/downloads/postgres-postgresql-downloads> into
`C:\gymos\tools`.

Choose a password for the `postgres` superuser and keep it in your password
manager. It is used only for setup and restores, never by the app, and is
never written into `.env`.

```powershell
$installer = Get-ChildItem C:\gymos\tools\postgresql-16*-windows-x64.exe | Select-Object -First 1
$secure    = Read-Host "Password for the postgres superuser" -AsSecureString
$pgPass    = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))

$run = Start-Process -Wait -PassThru -FilePath $installer.FullName -ArgumentList @(
    "--mode", "unattended", "--unattendedmodeui", "minimal",
    "--superpassword", $pgPass,
    "--serverport", "5432",
    "--prefix", "`"C:\Program Files\PostgreSQL\16`"",
    "--datadir", "`"C:\Program Files\PostgreSQL\16\data`"",
    "--disable-components", "stackbuilder,pgAdmin"
)
Remove-Variable pgPass, secure
"Installer finished with code $($run.ExitCode)"
Get-Service postgresql-x64-16
```

- Code `0`: installed. Code `3010`: installed, and **Windows wants a restart**.
  Do that outside working hours; you can carry on with this guide meanwhile.
- If the installer rejects an option, run it by double-clicking instead and
  choose: folder `C:\Program Files\PostgreSQL\16`, data folder
  `C:\Program Files\PostgreSQL\16\data`, port `5432`, your password, and untick
  Stack Builder and pgAdmin.

### 5b. This machine only, and modest memory

This sets `listen_addresses = 'localhost'` and memory limits suited to an 8 GB
machine shared with LV Design (128 MB shared buffers, 30 connections). The
installer's own `postgresql.conf` is not edited: the settings go to
`postgresql.auto.conf`, and can be undone with `ALTER SYSTEM RESET ALL`.
It asks for the `postgres` password.

```powershell
$PgBin = "C:\Program Files\PostgreSQL\16\bin"
& "$PgBin\psql.exe" -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 -f C:\gymos\app\scripts\windows\postgres-settings.sql
```

### 5c. Only connections from this machine

Replace the list of allowed connections with exactly two lines: this machine
over IPv4 and over IPv6. The original is kept beside it. The restart also
applies 5b.

```powershell
$hba = "C:\Program Files\PostgreSQL\16\data\pg_hba.conf"
Copy-Item $hba "$hba.before-gymos"
$rules = @(
    "# Gym Business OS: connections from this machine only, with a password.",
    "# TYPE  DATABASE  USER  ADDRESS       METHOD",
    "host    all       all   127.0.0.1/32  scram-sha-256",
    "host    all       all   ::1/128       scram-sha-256"
)
[IO.File]::WriteAllLines($hba, $rules, (New-Object Text.UTF8Encoding $false))
Restart-Service postgresql-x64-16
```

### 5d. No Windows Firewall opening for the database

The installer may add a firewall rule for PostgreSQL. This finds any rule for
port 5432 or for PostgreSQL's programs and switches off the inbound ones. It
touches no other rule.

```powershell
$byPort    = Get-NetFirewallPortFilter -Protocol TCP | Where-Object { $_.LocalPort -contains "5432" } | Get-NetFirewallRule
$byProgram = Get-NetFirewallApplicationFilter | Where-Object { $_.Program -like "*\PostgreSQL\*" } | Get-NetFirewallRule
$found = @($byPort) + @($byProgram) | Where-Object { $_ } | Sort-Object Name -Unique
$found | Select-Object DisplayName, Direction, Enabled, Action
$found | Where-Object { $_.Direction -eq "Inbound" -and $_.Enabled -eq "True" } | Disable-NetFirewallRule
```

If it lists nothing, there was no rule.

### 5e. Check

```powershell
Get-NetTCPConnection -State Listen -LocalPort 5432 | Select-Object LocalAddress, LocalPort
& "$PgBin\psql.exe" -h 127.0.0.1 -U postgres -At -c "SELECT type, address FROM pg_hba_file_rules" -c "SHOW listen_addresses" -c "SHOW shared_buffers" -c "SHOW max_connections"
"{0:N0} MB used by PostgreSQL" -f ((Get-Process postgres | Measure-Object WorkingSet64 -Sum).Sum / 1MB)
```

Expect: listening on `127.0.0.1` and `::1` only; two rules, `127.0.0.1/32` and
`::1/128`; `localhost`; `128MB`; `30`; well under 300 MB.

---

## 6. The database and its two roles

This creates, as the superuser, everything the app needs, and nothing more:

- `gymos_owner` logs in, owns the database, and runs the app. It is **not** a
  superuser, cannot create roles or databases, and cannot bypass the gym
  isolation rules.
- `gymos_app` cannot log in. Every web request switches to it, so one gym
  never sees another's data.
- The database `gymos`, which only `gymos_owner` may connect to.

It asks for the `postgres` password, then twice for a **new password for
`gymos_owner`**. Use **letters and digits only** (it goes into a web address
in step 8), and keep it in your password manager. The script is safe to run
again if it stops half-way.

```powershell
& "$PgBin\psql.exe" -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 -f C:\gymos\app\scripts\windows\create-database.sql
```

It ends with `Done: roles gymos_owner and gymos_app, and the database gymos owned by gymos_owner.`

---

## 7. The app's own Python

Use the Python 3.12.10 already on the server to make the app's **own** copy
inside `C:\gymos\app`. Nothing is installed system-wide, and `PATH` is not
changed.

```powershell
py -0p
```

It prints the installed Pythons with their paths, such as
`-V:3.12 *  C:\Program Files\Python312\python.exe`. (If `py` is not found,
`Get-Command python | Select-Object Source` shows it. That only reads.)

```powershell
$Python = "C:\Program Files\Python312\python.exe"   # the path printed above
& $Python --version                                  # must say Python 3.12.10

& $Python -m venv C:\gymos\app\.venv
$Venv = "C:\gymos\app\.venv\Scripts\python.exe"
& $Venv -m pip install --upgrade pip
& $Venv -m pip install -r C:\gymos\app\requirements.txt
```

If you open a new PowerShell window later, set these again first:

```powershell
$Venv  = "C:\gymos\app\.venv\Scripts\python.exe"
$PgBin = "C:\Program Files\PostgreSQL\16\bin"
$nssm  = "C:\nssm\win64\nssm.exe"
$svcPassword = Read-Host "gymos-svc password"
```

---

## 8. The settings file (`.env`)

This makes the file with a new random secret key and a placeholder for the
`gymos_owner` password, then opens it in Notepad.

```powershell
$secret = & $Venv -c "import secrets; print(secrets.token_urlsafe(50))"
@"
SECRET_KEY=$secret
DEBUG=False
ALLOWED_HOSTS=gymtest.<domain>,127.0.0.1,localhost
CSRF_TRUSTED_ORIGINS=https://gymtest.<domain>
BEHIND_HTTPS_PROXY=True
DATABASE_URL=postgres://gymos_owner:PUT-THE-GYMOS-OWNER-PASSWORD-HERE@127.0.0.1:5432/gymos
SERVE_HOST=127.0.0.1
SERVE_PORT=8100
SERVE_THREADS=8
LOG_DIR=C:\gymos\logs
DB_CONN_MAX_AGE=60
HEAVY_FILES_AT_ONCE=2
HEAVY_FILES_WAIT_SECONDS=15
"@ | Set-Content -Path C:\gymos\app\.env -Encoding ASCII
Remove-Variable secret
notepad C:\gymos\app\.env
```

In Notepad, replace `PUT-THE-GYMOS-OWNER-PASSWORD-HERE` with the `gymos_owner`
password from step 6, replace both `<domain>`, then save and close. The file
inherits the `C:\gymos\app` permissions from step 3: administrators and SYSTEM
can change it, `gymos-svc` can only read it.

**Every setting, and what to put**

| Setting | Put | Why |
|---|---|---|
| `SECRET_KEY` | Made for you above | Signs sign-in sessions. With `DEBUG=False` the app refuses to start unless it is at least 50 random characters. |
| `DEBUG` | `False` | `True` shows code and data on error pages. The service refuses to start with `True`. Demo logins only ever work with `True`. |
| `ALLOWED_HOSTS` | `gymtest.<domain>,127.0.0.1,localhost` | Addresses the app answers to. Any other gets "Bad Request (400)". |
| `CSRF_TRUSTED_ORIGINS` | `https://gymtest.<domain>` | Forms are accepted only from this address. Exactly this, with `https://`. |
| `BEHIND_HTTPS_PROXY` | `True` | Cloudflare handles HTTPS; this lets the app know a request through the tunnel was HTTPS. |
| `DATABASE_URL` | `postgres://gymos_owner:PASSWORD@127.0.0.1:5432/gymos` | The owner role, never `postgres`. Use `127.0.0.1`, not `localhost`. |
| `SERVE_HOST` | `127.0.0.1` | This machine only. The service refuses any other address. |
| `SERVE_PORT` | `8100` | Never 8000. |
| `SERVE_THREADS` | `8` | Requests handled at once; more wait in a queue. |
| `LOG_DIR` | `C:\gymos\logs` | Where errors are written (`gymos-errors.log`). |
| `DB_CONN_MAX_AGE` | `60` | Seconds a database connection is kept for reuse. |
| `HEAVY_FILES_AT_ONCE` | `2` | PDF/Excel reports built at once. One worst-case PDF uses about 370 MB. |
| `HEAVY_FILES_WAIT_SECONDS` | `15` | How long a third download waits for a turn before "try again in a minute". |
| `STATIC_ROOT`, `DEMO_LOGINS` | leave out | Defaults are right. `DEMO_LOGINS` does nothing when `DEBUG=False`. |

---

## 9. Create the tables, collect the stylesheets, make your account

These run as `gymos_owner`, from `.env`.

```powershell
& $Venv C:\gymos\app\manage.py migrate
& $Venv C:\gymos\app\manage.py collectstatic --noinput
& $Venv C:\gymos\app\manage.py check --deploy
```

`check --deploy` should report exactly two warnings, `security.W004` and
`security.W008`. Both are about forcing HTTPS, which Cloudflare does here.
Anything else needs fixing first.

Make your own platform administrator login (it asks for a password twice):

```powershell
& $Venv C:\gymos\app\manage.py create_platform_admin --name "Your Name" --phone 07XXXXXXXX
```

---

## 10. Test-run it by hand

```powershell
& $Venv C:\gymos\app\serve.py
```

It should print `Gym Business OS on http://127.0.0.1:8100 with 8 threads`. If it
prints `Not starting: …`, the message says what to fix. Leave it running and,
in a **second** PowerShell window:

```powershell
(Invoke-WebRequest http://127.0.0.1:8100/ -UseBasicParsing).Content -match "Database: <strong>connected"
(Invoke-WebRequest http://127.0.0.1:8100/static/css/app.css -UseBasicParsing).StatusCode
Get-NetTCPConnection -State Listen -LocalPort 8100 | Select-Object LocalAddress, LocalPort
```

Expect `True`, `200`, and only `127.0.0.1`. Then stop it with **Ctrl+C** in the
first window.

---

## 11. Give `gymos-svc` its two rights, and prove what it can reach

### 11a. The rights

A service needs **Log on as a service**; a scheduled job with a stored
password needs **Log on as a batch job**. Grant both to `gymos-svc` only:

1. Run `secpol.msc`.
2. *Local Policies* → *User Rights Assignment*.
3. Double-click **Log on as a service** → *Add User or Group…* → type
   `gymos-svc` → *Check Names* → *OK* → *OK*. Do not remove anyone already listed.
4. The same for **Log on as a batch job**.

Check, without changing anything (both lines must say `True`):

```powershell
$sid = (Get-LocalUser gymos-svc).SID.Value
secedit /export /areas USER_RIGHTS /cfg C:\gymos\tools\rights-check.inf | Out-Null
foreach ($right in "SeServiceLogonRight", "SeBatchLogonRight") {
    $line = Select-String -Path C:\gymos\tools\rights-check.inf -Pattern "^$right\s*=" | Select-Object -First 1
    "{0}: {1}" -f $right, ($line.Line -match [regex]::Escape($sid))
}
Remove-Item C:\gymos\tools\rights-check.inf
```

### 11b. Prove the gym account cannot reach LV Design

This runs `check-isolation.ps1` once **as `gymos-svc`**. It only tries to read,
never writes outside `C:\gymos\logs`, and records only "can read" or "cannot
read" for each place: no file names, no contents.

```powershell
$check = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument '-NoProfile -ExecutionPolicy Bypass -File "C:\gymos\app\scripts\windows\check-isolation.ps1"'
Register-ScheduledTask -TaskPath "\GymOS\" -TaskName "Isolation check" -Action $check `
    -User "$env:COMPUTERNAME\gymos-svc" -Password $svcPassword -RunLevel Limited | Out-Null
Start-ScheduledTask -TaskPath "\GymOS\" -TaskName "Isolation check"
Start-Sleep -Seconds 20
Get-Content C:\gymos\logs\isolation-check.txt
Unregister-ScheduledTask -TaskPath "\GymOS\" -TaskName "Isolation check" -Confirm:$false
```

It must end with **`RESULT: OK`**: every LV Design place and the tunnel token
*cannot read*; the gym app, its Python and the database tools *can read*.

**If any LV Design place says `CAN READ`, stop here.** It means that folder
still lets every account on the machine read it (the Windows default for
folders at the top of `C:\`), so `gymos-svc` can too, and so could any other
account. Closing that for the gym account alone needs one "deny" line on that
folder, for `gymos-svc` only. It does not change LV Design's own access or
anyone else's, and it is undone with `/remove:d`. **This is the one change to
LV Design's folders and it is your decision.** If you agree, run only the lines
for the places that said `CAN READ`:

```powershell
icacls "C:\apps\lv_design_engine"   /deny "gymos-svc:(OI)(CI)F"
icacls "C:\LV-Data"                 /deny "gymos-svc:(OI)(CI)F"
icacls "C:\ProgramData\cloudflared" /deny "gymos-svc:(OI)(CI)F"

# To undo one later:   icacls "C:\LV-Data" /remove:d gymos-svc
```

Then run the check again (the block above) until it says `RESULT: OK`.

If a *can read* line for the gym app fails instead, the step-3 permissions are
wrong, or Python is installed somewhere `gymos-svc` cannot read.

---

## 12. The Windows service, as `gymos-svc`

nssm is already on the server at `C:\nssm\win64\nssm.exe`.

```powershell
$nssm = "C:\nssm\win64\nssm.exe"

& $nssm install GymOSTest "C:\gymos\app\.venv\Scripts\python.exe" "C:\gymos\app\serve.py"
& $nssm set GymOSTest ObjectName "$env:COMPUTERNAME\gymos-svc" $svcPassword
& $nssm set GymOSTest AppDirectory "C:\gymos\app"
& $nssm set GymOSTest DisplayName "Gym Business OS (test)"
& $nssm set GymOSTest Description "Gym app for testers on http://127.0.0.1:8100, via Cloudflare Tunnel. Runs as gymos-svc."
& $nssm set GymOSTest Start SERVICE_AUTO_START
& $nssm set GymOSTest DependOnService postgresql-x64-16
& $nssm set GymOSTest AppPriority BELOW_NORMAL_PRIORITY_CLASS
& $nssm set GymOSTest AppEnvironmentExtra PYTHONUNBUFFERED=1
& $nssm set GymOSTest AppStdout "C:\gymos\logs\service-out.log"
& $nssm set GymOSTest AppStderr "C:\gymos\logs\service-err.log"
& $nssm set GymOSTest AppRotateFiles 1
& $nssm set GymOSTest AppRotateOnline 1
& $nssm set GymOSTest AppRotateBytes 10485760
& $nssm set GymOSTest AppExit Default Restart
& $nssm set GymOSTest AppRestartDelay 5000

& $nssm start GymOSTest
Get-CimInstance Win32_Service -Filter "Name='GymOSTest'" | Select-Object Name, State, StartMode, StartName
```

It must say `Running`, `Auto`, and `StartName` must end in `\gymos-svc`.
If it does not start, read `C:\gymos\logs\service-err.log`. A "logon failure"
means a step-11a right is missing or the password was mistyped.

Check this app's Python processes run at below-normal priority. This only
looks at processes running `C:\gymos\app\serve.py`, never LV Design's:

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*C:\gymos\app\serve.py*" } |
    ForEach-Object { Get-Process -Id $_.ProcessId } |
    Select-Object Id, PriorityClass, @{n="MemoryMB"; e={[int]($_.WorkingSet64/1MB)}}
```

---

## 13. The nightly backup and the evening billing job, as `gymos-svc`

Both run with Windows PowerShell 5.1 (`powershell.exe`), as `gymos-svc`, at
below-normal priority, and write their own log.

```powershell
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -Priority 7 -ExecutionTimeLimit (New-TimeSpan -Hours 2)

# Every night at 02:15: back up the database, keep 14 days.
$backup = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument '-NoProfile -ExecutionPolicy Bypass -File "C:\gymos\app\scripts\windows\backup.ps1" -BackupDir "C:\gymos\backups" -KeepDays 14'
Register-ScheduledTask -TaskPath "\GymOS\" -TaskName "Nightly backup" -Action $backup `
    -Trigger (New-ScheduledTaskTrigger -Daily -At "02:15") -Settings $settings `
    -User "$env:COMPUTERNAME\gymos-svc" -Password $svcPassword -RunLevel Limited

# Every evening at 23:30: issue the corporate bills that are due.
$bills = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument '-NoProfile -ExecutionPolicy Bypass -File "C:\gymos\app\scripts\windows\issue-corporate-bills.ps1"'
Register-ScheduledTask -TaskPath "\GymOS\" -TaskName "Corporate bills" -Action $bills `
    -Trigger (New-ScheduledTaskTrigger -Daily -At "23:30") -Settings $settings `
    -User "$env:COMPUTERNAME\gymos-svc" -Password $svcPassword -RunLevel Limited
```

**Run each once now.** This is the real test of the scripts on this server's
PowerShell 5.1. `LastTaskResult` must be `0`.

```powershell
Start-ScheduledTask -TaskPath "\GymOS\" -TaskName "Nightly backup"
Start-Sleep -Seconds 30
Get-ScheduledTaskInfo -TaskPath "\GymOS\" -TaskName "Nightly backup" | Select-Object LastRunTime, LastTaskResult
Get-Content C:\gymos\logs\backup.log -Tail 5
Get-ChildItem C:\gymos\backups

Start-ScheduledTask -TaskPath "\GymOS\" -TaskName "Corporate bills"
Start-Sleep -Seconds 30
Get-ScheduledTaskInfo -TaskPath "\GymOS\" -TaskName "Corporate bills" | Select-Object LastRunTime, LastTaskResult
Get-Content C:\gymos\logs\corporate-bills.log -Tail 5
```

If either does not end with `0` and a "Backup written" / "Done" line, see
"If a script misbehaves on PowerShell 5.1" near the end.

**Copy the backups to a second place every day.** They hold members' personal
data: the place must be as locked down as `C:\gymos\backups`, and must respect
Rwanda's data protection law (law 058/2021) before anything leaves the country.

---

## 14. Cloudflare: Access first, then the address

Do this in the Cloudflare dashboard. **Set up Access before adding the public
hostname**, so the app is never reachable without the gate, even for a minute.
Nothing here changes the tunnel's settings on the server, restarts
`Cloudflared`, or touches LV Design's hostname.

### 14a. Turn on one-time PIN sign-in

Zero Trust → *Settings* (or *Integrations*) → *Authentication* → *Login
methods* → *Add new* → **One-time PIN**. Testers then sign in with a 6-digit
code emailed to them. Cloudflare only sends a code to an address an Access
policy allows.

### 14b. Three Access applications

Zero Trust → *Access* → *Applications* → *Add an application* → *Self-hosted*.

**A. "Gym test"**: everything, for the testers.

- Domain: `gymtest.<domain>`, path empty.
- Session duration: **24 hours**.
- Policy "Testers": action **Allow**, include **Emails**: everyone who will
  use the app: you, the gym owner and staff, company officers who use the
  company portal, and any member or company employee who will open a card
  link during the test (see "Card links" below).

**B. "Gym test: door tablet"**: the check-in tablet at the gym door.

- Domain: `gymtest.<domain>` with path `tablet`, and a second destination
  `gymtest.<domain>` with path `tablet/*`. (A path with `/*` does not cover
  the bare `tablet` itself, so both are needed.)
- Session duration: **1 month**, the longest Access allows.
- Policy "Door tablet": action **Allow**, include **Emails**: one address the
  gym reads (for example the front desk's email).

On the tablet, open `https://gymtest.<domain>/tablet/`, sign in with that
address once, then pair the tablet as usual (the owner makes a pairing code in
the app). Access asks again about once a month: someone at the desk types the
emailed code on the tablet. More specific paths win in Access, so this policy,
not A's, decides the tablet pages, and the tablet's address does not open any
staff page.

Why a long session and not a service token or device rule: a service token
must be sent by the client in a special header, which an ordinary tablet
browser cannot do; a device rule needs Cloudflare's WARP app on the tablet.
A month-long session needs nothing on the tablet.

Check *Settings* → *Authentication* → *Global session timeout*. If it is set
shorter than a month, the tablet is asked that often instead. **Do not change
it** if another application of yours relies on it; a shorter interval only
means the tablet is asked more often.

**C. "Gym test: static files"**: stylesheets, JavaScript and fonts.

- Domain: `gymtest.<domain>` with path `static/*`.
- Policy "Public files": action **Bypass**, include **Everyone**.

Needed because the tablet (application B) loads its stylesheet and scripts
from `/static/`, which would otherwise fall under application A and be
refused for the tablet's address. `/static/` holds only the app's own CSS,
JavaScript and fonts: no data, nothing about any gym or person.

### 14c. The public hostname

Zero Trust → *Networks* → *Tunnels* → your tunnel → *Public Hostname* → *Add a
public hostname*:

- Subdomain `gymtest`, domain `<domain>`
- Service type **HTTP**, URL **`127.0.0.1:8100`**
- Leave every other option as it is.

It takes effect within a minute, with no restart of `Cloudflared` and no
interruption to LV Design. Do not edit the existing hostname.

Optional: add a Cloudflare redirect from `http://gymtest.<domain>` to
`https://gymtest.<domain>` **for this hostname only**. Sign-in works only
over HTTPS.

### 14d. Check the gate works

In a private browser window:

1. `https://gymtest.<domain>/`: Cloudflare's sign-in page. An address on
   the list gets a code and then the app; any other address gets no code.
2. `https://gymtest.<domain>/static/css/app.css`: opens straight away (C).
3. `https://gymtest.<domain>/tablet/`: Cloudflare asks again, and only the
   tablet's address is accepted (B).

### Card links: members and company employees

Members open their card from a link (`/card/…`), and company employees from
theirs (`/e/…`). Behind application A, **only people on the email list can
open them**. For this test, that is the recommendation: give card links only
to members and employees whose email is on the list. Every address that signs
in uses one of the 50 free places.

If real members who are not testers must use their cards during the test, add
a fourth application, **only with your agreement**:

- **D. "Gym test: card links"**: paths `card/*`, `api/v1/card/*` and `e/*` on
  `gymtest.<domain>`, policy action **Bypass**, include **Everyone**.

What then protects those pages, from the app itself:

- **The link is the key.** Each link carries a random 32-byte token (about
  10⁷⁷ possibilities), so links cannot be guessed. Staff can replace a
  member's link at any time, which stops the old one.
- **A link opens one person's card and nothing else.** No list of members, no
  staff pages, no money. The phone number is shown masked. The pages tell
  browsers and search engines not to keep, pass on, or index them.
- **An employee card works on one phone only.** The first phone that opens it
  keeps a secret, and other phones are refused; the QR code on it changes every
  30 seconds, so a screenshot stops working.
- **What a leaked member link allows:** seeing that member's card and booking
  or cancelling their classes. Not payments: renewing is a request the desk
  must accept.
- Bypassed requests are **not logged by Access**.

The tablet pages are not bypassed, and should not be: the 6-digit pairing code
a new tablet types is not limited in how often it can be guessed, so it stays
behind application B.

### Company officers

Company officers use the company portal (`/company/…`) after signing in to
the app. Put their emails on application A's list; nothing else is needed.

### Good to know

- A page left open longer than the Access session (24 hours for A) stops
  updating, because its background refreshes are refused. Reloading the page
  asks for a new code.
- Cloudflare's free plan covers up to 50 people. The tablet's address counts
  as one.

---

## 15. Add the gym and its owner

1. Open `https://gymtest.<domain>/accounts/login/`, pass Cloudflare's code,
   and sign in with the account from step 9.
2. Open `https://gymtest.<domain>/platform/` → **Add a gym**: the gym's name,
   the owner's name and phone number.
3. The next page shows the owner's **temporary password once**. Give it to the
   owner (and add their email to application A). They choose their own
   password at first sign-in.

---

## 16. Final checks

```powershell
# The gym app answers on this machine.
(Invoke-WebRequest http://127.0.0.1:8100/ -UseBasicParsing).Content -match "Database: <strong>connected"

# The gym service runs as the limited account, never LocalSystem.
Get-CimInstance Win32_Service -Filter "Name='GymOSTest'" | Select-Object Name, State, StartName

# Free memory: must stay above 1,500 MB, also while LV Design converts a file.
"{0:N0} MB free" -f ((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1KB)

# LV Design's service is still running (this only reads its status).
Get-Service LVDesignEngine | Select-Object Name, Status
```

And in a browser: **LV Design still answers on its own public address**, as
before, and `https://gymtest.<domain>` shows Cloudflare's sign-in, then the
app.

| You see | It means | Fix |
|---|---|---|
| "Application: running, Database: connected" | Working | — |
| Pages with no styling | Stylesheets not collected, or application C missing | `collectstatic --noinput`, `& $nssm restart GymOSTest`; check C |
| "Bad Request (400)" | Address not in `ALLOWED_HOSTS` | Fix `.env`, restart |
| "Forbidden (403) CSRF" | `CSRF_TRUSTED_ORIGINS` or `BEHIND_HTTPS_PROXY` wrong, or `http://` used | Fix `.env`, restart |
| Cloudflare error 502 | The service is not running | `Get-Content C:\gymos\logs\service-err.log -Tail 30` |

---

## Updating the app later

Back up first, then:

```powershell
$Venv = "C:\gymos\app\.venv\Scripts\python.exe"; $nssm = "C:\nssm\win64\nssm.exe"
Start-ScheduledTask -TaskPath "\GymOS\" -TaskName "Nightly backup"; Start-Sleep -Seconds 60
& $nssm stop GymOSTest
git -C C:\gymos\app pull
& $Venv -m pip install -r C:\gymos\app\requirements.txt
& $Venv C:\gymos\app\manage.py migrate
& $Venv C:\gymos\app\manage.py collectstatic --noinput
& $nssm start GymOSTest
```

---

## Restoring a backup

Restore into a **new** database, never over the live one. First make it, as
`postgres`, owned by `gymos_owner` (asks for the `postgres` password):

```powershell
& "C:\Program Files\PostgreSQL\16\bin\createdb.exe" -h 127.0.0.1 -U postgres -O gymos_owner -E UTF8 -T template0 gymos_restored
```

Then restore into it, as `gymos_owner` (from `.env`). The script refuses the
live database and any database that already has tables:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\gymos\app\scripts\windows\restore.ps1 `
    -BackupFile C:\gymos\backups\gymos-2026-12-07-021500.dump -TargetDatabase gymos_restored
```

It prints counts (gyms, members, payments, protected tables, permanent-record
rules) to compare with what you expect. To switch the app to it:

```powershell
notepad C:\gymos\app\.env        # change /gymos at the end of DATABASE_URL to /gymos_restored
& "C:\nssm\win64\nssm.exe" restart GymOSTest
```

---

## Where to look when something goes wrong

| File | What is in it |
|---|---|
| `C:\gymos\logs\gymos-errors.log` | Every error inside the app, with detail, and security warnings. Ten files of 5 MB at most. |
| `C:\gymos\logs\service-err.log` | What the service printed, including why it refused to start (`Not starting: …`). |
| `C:\gymos\logs\backup.log` | Every backup: file name and size, or `BACKUP FAILED` and why. |
| `C:\gymos\logs\corporate-bills.log` | Every evening's billing run. |
| `C:\gymos\logs\isolation-check.txt` | The last isolation check (step 11b). |
| `C:\Program Files\PostgreSQL\16\data\log` | The database's own log. |

```powershell
Get-Content C:\gymos\logs\gymos-errors.log -Tail 50
```

Expected lines that are not faults:

- `Service Unavailable: /…/download…`: the big-file limit made someone wait.
- `Forbidden (CSRF …)`: a form was refused, usually an old page or `http://`.
- `Invalid HTTP_HOST header`: something tried the app under another name.

---

## If a script misbehaves on PowerShell 5.1

The scripts use only what Windows PowerShell 5.1 has (checked with Microsoft's
PSScriptAnalyzer against its 5.1 profile), and were run end to end on
PowerShell 7.4. If step 13's first run fails on this server and the log points
at PowerShell itself rather than the database or a password, use a portable
PowerShell 7.4. It is a folder, not an installation: no change to `PATH`, no
restart.

```powershell
Invoke-WebRequest https://github.com/PowerShell/PowerShell/releases/download/v7.4.6/PowerShell-7.4.6-win-x64.zip -OutFile C:\gymos\tools\pwsh.zip -UseBasicParsing
Expand-Archive C:\gymos\tools\pwsh.zip -DestinationPath C:\gymos\tools\pwsh
& C:\gymos\tools\pwsh\pwsh.exe -NoProfile -Command '$PSVersionTable.PSVersion.ToString()'
```

Then make both tasks use it, and run step 13's checks again:

```powershell
foreach ($name in "Nightly backup", "Corporate bills") {
    $task = Get-ScheduledTask -TaskPath "\GymOS\" -TaskName $name
    $action = New-ScheduledTaskAction -Execute "C:\gymos\tools\pwsh\pwsh.exe" -Argument ($task.Actions[0].Arguments -replace '-ExecutionPolicy Bypass ', '')
    Set-ScheduledTask -TaskPath "\GymOS\" -TaskName $name -Action $action -User "$env:COMPUTERNAME\gymos-svc" -Password $svcPassword | Out-Null
}
```

---

## Things to know

- **One copy only.** One service, one `serve.py`. The big-file limit counts
  within one process, and two copies cannot share port 8100.
- **Who can do what in the database.** `postgres` (superuser) is used only in
  steps 5 and 6 and to create a database to restore into; its password lives
  in your password manager only. The app, its migrations, backups and restores
  run as `gymos_owner`, which owns only the `gymos` database. Each web request
  then switches to `gymos_app`, so one gym cannot see another's data.
- **What the gym account can reach.** `gymos-svc` reads `C:\gymos\app` and
  `C:\gymos\tools`, writes `C:\gymos\logs` and `C:\gymos\backups`, and
  (proved in step 11b) cannot read LV Design's folders or the tunnel token.
- **HTTPS is Cloudflare's job.** The app does not redirect to HTTPS itself, so
  the check on `http://127.0.0.1:8100` keeps working.
- **Memory.** Measured on a Linux test machine: the app about 85 to 95 MB, and
  PostgreSQL with these settings well under 300 MB, at rest. One worst-case PDF
  report (two lists of 20,000 rows) adds about 370 MB for about 40 seconds;
  as Excel, about 45 MB for a second. At most 2 are built at once.
