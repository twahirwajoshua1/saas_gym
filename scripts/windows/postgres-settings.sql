-- Settings for PostgreSQL on the shared Windows test server. Run ONCE, as the
-- postgres superuser (docs/WINDOWS_SERVER_SETUP.md, step 4c), then restart the
-- PostgreSQL service.
--
--   & "C:\Program Files\PostgreSQL\16\bin\psql.exe" -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 -f C:\gymos\app\scripts\windows\postgres-settings.sql
--
-- ALTER SYSTEM writes these to postgresql.auto.conf, which is read after
-- postgresql.conf and wins over it. The installer's own file is not edited.
-- To undo one:  ALTER SYSTEM RESET <name>;   To undo all:  ALTER SYSTEM RESET ALL;

-- This machine only. Nothing on the network can reach the database.
ALTER SYSTEM SET listen_addresses = 'localhost';

-- Modest memory for an 8 GB machine shared with another application.
-- The app uses at most one connection per web thread (8) plus the nightly
-- jobs, so 30 is plenty; each idle connection costs a few megabytes.
ALTER SYSTEM SET max_connections = 30;
ALTER SYSTEM SET shared_buffers = '128MB';
ALTER SYSTEM SET work_mem = '4MB';
ALTER SYSTEM SET maintenance_work_mem = '64MB';
-- Only a hint to the planner about the operating system's file cache; it
-- reserves no memory.
ALTER SYSTEM SET effective_cache_size = '512MB';

\echo 'Saved. Restart the PostgreSQL service for these to take effect.'
