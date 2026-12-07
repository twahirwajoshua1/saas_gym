-- One-time database setup for Gym Business OS. Run ONCE, as the postgres
-- superuser, from the setup guide (docs/WINDOWS_SERVER_SETUP.md, step 2d):
--
--   & "C:\Program Files\PostgreSQL\16\bin\psql.exe" -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 -f C:\gymos\app\scripts\windows\create-database.sql
--
-- After this, the superuser is not needed for running the app, and its
-- password is never written into .env.
--
-- Safe to run again: anything already there is left as it is, so a run that
-- was stopped half-way can simply be repeated.
--
-- Two roles:
--   gymos_owner  logs in, owns the database and its tables, runs migrations
--                and the app. Not a superuser, cannot create roles or
--                databases, cannot bypass row-level security.
--   gymos_app    cannot log in. Every web request switches to it, and the
--                row-level security policies apply to it, so one gym never
--                sees another's data.

SELECT 'CREATE ROLE gymos_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gymos_owner') \gexec

-- Asks for the password twice and sends it already scrambled, so it never
-- appears in a log or on screen. Letters and digits only: it goes into
-- DATABASE_URL, a web address, where @ : / % # would break it.
\echo 'Choose the password for gymos_owner (letters and digits only):'
\password gymos_owner

SELECT 'CREATE ROLE gymos_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gymos_app') \gexec

-- The app's first migration grants gymos_app to the user running it. Only a
-- superuser, or a role holding the "admin option" on gymos_app, may do that.
-- The admin option lets gymos_owner hand gymos_app (which has less power than
-- gymos_owner itself) to other roles; it gives it nothing more.
GRANT gymos_app TO gymos_owner WITH ADMIN OPTION;

SELECT 'CREATE DATABASE gymos OWNER gymos_owner ENCODING ''UTF8'' TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'gymos') \gexec

-- Only gymos_owner may connect to this database.
REVOKE ALL ON DATABASE gymos FROM PUBLIC;

\echo 'Done: roles gymos_owner and gymos_app, and the database gymos owned by gymos_owner.'
