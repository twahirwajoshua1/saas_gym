"""
Runs the application for real, with waitress, on a server.

    python serve.py

It reads everything from `.env` (see `.env.example`):

    SERVE_HOST   where to listen         default 127.0.0.1
    SERVE_PORT   which port              default 8100
    SERVE_THREADS  requests at once      default 8

On a developer's computer, keep using `python manage.py runserver`: it reloads
when code changes and shows detailed errors. This command does neither.

It refuses to start when something would be unsafe with real data: debug mode
on, a listening address other than this machine, or the stylesheets not
collected yet. The secret key is checked by the settings themselves.
"""

import os
import sys
from pathlib import Path

# Only these addresses mean "this machine". The app trusts the HTTPS header a
# tunnel sends, which is only safe while nobody else can reach it directly.
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def refuse(reason: str) -> None:
    print(f"Not starting: {reason}", file=sys.stderr)
    sys.exit(1)


def waitress_options(settings) -> dict:
    """
    How waitress is set up, from the settings. Kept separate so the test suite
    checks the same options the server uses.
    """
    options = {
        "host": settings.SERVE_HOST,
        "port": settings.SERVE_PORT,
        "threads": settings.SERVE_THREADS,
        # Shown in the Server header instead of "waitress".
        "ident": "gymos",
        # Django refuses uploads over 6 MB; nothing bigger needs reading in.
        "max_request_body_size": 10 * 1024 * 1024,
    }
    if settings.BEHIND_HTTPS_PROXY:
        # Waitress removes forwarding headers it has not been told to trust,
        # which would make every request look like plain HTTP to the app.
        # The tunnel connects from this machine, so trust its HTTPS header
        # from here and from nowhere else.
        options.update(
            trusted_proxy="127.0.0.1",
            trusted_proxy_count=1,
            trusted_proxy_headers={"x-forwarded-proto"},
        )
    return options


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    # Loads the settings (and checks the secret key) and the whole app now,
    # so a mistake stops the start instead of the first visitor's request.
    from django.core.wsgi import get_wsgi_application

    application = get_wsgi_application()

    from django.conf import settings

    if settings.DEBUG:
        refuse(
            "DEBUG is True. Debug pages show code and data to anybody who causes "
            "an error. Set DEBUG=False in .env, or use `python manage.py runserver` "
            "on your own computer."
        )
    if settings.SERVE_HOST not in LOOPBACK:
        refuse(
            f"SERVE_HOST is {settings.SERVE_HOST}. This app is meant to be reached "
            "only through the tunnel on this machine: use 127.0.0.1."
        )
    if not (Path(settings.STATIC_ROOT) / "css" / "app.css").exists():
        refuse(
            f"the stylesheets are not in {settings.STATIC_ROOT} yet. "
            "Run `python manage.py collectstatic --noinput` first."
        )

    from waitress import serve

    options = waitress_options(settings)
    print(
        f"Gym Business OS on http://{options['host']}:{options['port']} "
        f"with {options['threads']} threads. Stop with Ctrl+C.",
        flush=True,
    )
    serve(application, **options)


if __name__ == "__main__":
    main()
