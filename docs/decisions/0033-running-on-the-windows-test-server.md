# 0033 — Running on the Windows test server

Date: 6 December 2026

## The situation

About 20 testers, with real gym data mixed with invented data, on a Windows
Server 2022 machine (4 cores, 8 GB) that already runs another production
application, LV Design, on port 8000. No Docker, no Node. Python 3.12. PostgreSQL 16
installed natively. Reached at `https://gymtest.<domain>` through Cloudflare
Tunnel, which forwards to `http://127.0.0.1:8100`.

Nothing about how the app behaves for its users changed. Only what it needs to
run safely there.

## What was decided

**waitress, one process, eight threads (`serve.py`).** It runs on Windows,
needs nothing compiled, and one process keeps memory predictable on a shared
machine. `serve.py` refuses to start with `DEBUG=True`, with a listening
address other than this machine, or before `collectstatic`. `runserver` stays
for development.

**Waitress must be told to trust the tunnel's HTTPS header.** By default
waitress 3 deletes `X-Forwarded-Proto` before Django sees it, so every request
would look like plain HTTP and links the app builds would start `http://`.
With `BEHIND_HTTPS_PROXY=True`, `serve.py` trusts that one header from
127.0.0.1 only. Without it, a forged header is dropped. Both are tested.

**WhiteNoise, without renamed ("hashed") file names.** Hashed names cache
better, but if someone forgets `collectstatic` after an update, every page
breaks. Without them, the worst case is an old stylesheet for a minute. For an
operator who is not a Django specialist, that trade is right.

**With `DEBUG=False`, the app will not start on a weak secret key** (shorter
than 50 characters, Django's throwaway kind, or the example value). The rule
is the one `check --deploy` uses. Cookies are HTTPS-only. Demo names are off
in settings and checked again at sign-in, so nothing can switch them on with
`DEBUG` off. The continuous-integration key was lengthened to pass the rule.

**Database connections are kept for 60 seconds.** This was checked against
the second lock on gym isolation, which works by changing settings on the
connection itself. Every request sets the person, gym and company from scratch
and resets them (or closes the connection) at the end, and no response is
streamed after that reset. So a reused connection carries nothing over. A test
signs in at one gym and then another on the same connection to prove it.

**Big files, two at a time.** Measured at the report's own limit (two lists of
20,000 rows): the PDF takes about 370 MB and 40 seconds of one processor, the
Excel file about 45 MB and a second. A process-wide limit (`apps/core/heavy.py`)
lets two build at once; a third waits up to 15 seconds and then sees "try
again in a minute" (503, `Retry-After: 60`). It covers the gym report, the
company report and the spreadsheet exports. It works because there is one
process; a second process would have its own allowance.

**Errors go to a file** in `LOG_DIR`, ten files of 5 MB at most. Without
`LOG_DIR` (a developer's computer) nothing changes.

**`.env` may start with a byte-order mark.** Windows PowerShell 5.1 and some
editors put one there, and it silently hid the first setting. It is now
ignored.

**Backups and the billing job have PowerShell versions** in `scripts/windows`,
for Task Scheduler. They use full paths to PostgreSQL's tools and the
project's own Python, and never the system PATH. The password goes through
an environment variable of that one process, never a command line. A failed
backup deletes nothing old.

## Decided with the server's owner, 7 December 2026

**The app runs as its own Windows account, `gymos-svc`, never LocalSystem.**
LocalSystem could read and change LV Design's code and live data. The gym
folders are cut off from the permissions they would inherit from `C:\`
(which let every account read), and `gymos-svc` gets read access to the code
and write access to logs and backups only. A check script, run as that account,
proves it can read what the app needs and cannot read LV Design's folders or
the tunnel token; it records only "can" or "cannot", never names or contents.
Windows lets every account read new folders at the top of `C:\` by default, so
LV Design's folders probably need one "deny" line for `gymos-svc`. That is the
only change to LV Design's folders, and it is the owner's decision.

**The app runs as a database owner that is not a superuser.** The `postgres`
superuser creates two roles once (`scripts/windows/create-database.sql`):
`gymos_owner`, which logs in, owns the database and runs everything, but cannot
create roles or databases or bypass row-level security; and `gymos_app`, the
restricted role every web request switches to. `.env` never holds the
superuser's password.

This needed no change to the app, with one finding. The app's first migration
ends with `GRANT gymos_app TO CURRENT_USER`, which only a superuser, or a role
holding the *admin option* on `gymos_app`, may run, even when the role is
already a member. So the superuser grants `gymos_app` to `gymos_owner` WITH
ADMIN OPTION. That lets `gymos_owner` hand `gymos_app`, a role with less power
than itself, to others; it gives it nothing more. No table uses FORCE ROW LEVEL
SECURITY, so the owner, like a superuser before, is not held by the gym policies
when it acts as itself (platform pages, management commands), and the
SECURITY DEFINER lookup functions keep working. Proved by running every
migration and the full test suite as such a role, and by building the sample
data, backing up, restoring and serving the app from a fresh PostgreSQL as
`gymos_owner`. The restore script now checks the role instead of creating it,
since the owner may not create roles.

**The scripts run on the server's own Windows PowerShell 5.1**, called as
`powershell.exe` by the scheduled tasks; nothing is installed. Microsoft's
PSScriptAnalyzer, checked against its Windows PowerShell 5.1 profile, finds no
syntax, command or .NET type that 5.1 lacks, in the scripts or in any command
of the setup guide. They were run end to end on PowerShell 7.4; the first run
of each scheduled job on the server is their real 5.1 test, and a portable
PowerShell 7.4 folder (no installation, no PATH change) is the documented
fallback.

**Cloudflare Access in front, as three applications.** Everything for the
testers' emails (24-hour sessions); the door tablet's pages for one gym email,
with a one-month session, because a tablet browser cannot send a service token
and a device rule would need the WARP app on it; and `/static/`, bypassed,
because the tablet loads its stylesheet and scripts from there and those files
hold no data. Card links (`/card/`, `/e/`) stay behind the email list by
default; bypassing them is the owner's decision, and the guide says what then
protects them (an unguessable 32-byte link, one person's card only, one phone
for employee cards). The tablet's pages are never bypassed, because the
6-digit pairing code has no limit on guesses.

**PostgreSQL** listens on localhost only, accepts only 127.0.0.1 and ::1 with a
password, has any inbound firewall rule for it switched off, and is held to
modest memory (128 MB shared buffers, 30 connections), set with ALTER SYSTEM
so the installer's own file is untouched.

## What this does not settle

- The steps that only exist on Windows (the PostgreSQL installer's options,
  nssm, Task Scheduler, user rights, Cloudflare's dashboard) could not be run
  where this was written. Their PowerShell was checked against Microsoft's 5.1
  profile, and the scripts themselves were run against PostgreSQL 16.
- Whether LV Design's folders already keep other accounts out is unknown until
  the isolation check runs on the server.

## Where it lives

`serve.py`, `config/settings.py`, `apps/core/heavy.py`, `scripts/windows/`
(including `create-database.sql`, `postgres-settings.sql` and
`check-isolation.ps1`), `docs/WINDOWS_SERVER_SETUP.md`. Proved in
`tests/test_production.py`.
