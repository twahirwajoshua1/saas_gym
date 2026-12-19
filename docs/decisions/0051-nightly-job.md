# 0051. The nightly job

Decided with Joshua on 2026-12-19.

- **One command, once a night:** `python manage.py run_nightly`, started by Windows Task
  Scheduler. Steps today: forget who opened old posts, remove lapsed crew invitations,
  remove sign-in log entries older than 12 months.
- **Safe to run twice.** Every step can repeat without harm. A failing step does not stop
  the others; the run is marked failed and the command exits with an error.
- **Every run is written down** (start, finish, ok or failed, one line per step) and shown
  on the platform "Nightly job" page.
- **A warning** shows on every platform page if there has been no successful run for 26 hours.
- **Not included:** issuing corporate bills (money; open question 35) and an email about a
  missed night (open question 36).
