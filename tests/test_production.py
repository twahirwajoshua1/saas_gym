"""
Running the app on a real server: settings that only matter with DEBUG off,
the web server's options, static files, the error log, and the limit on big
files.

Settings are read once, when the app starts, so the tests that check what
happens at start-up run Python in a separate process with chosen values.
"""

import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse

from apps.core import heavy
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

PROJECT = Path(settings.BASE_DIR)
STRONG_KEY = "a-test-key-that-is-long-enough-and-varied-0123456789-abcdefghij"


def run_python(code: str, **env) -> subprocess.CompletedProcess:
    """Run a few lines of Python with the project's settings and these values."""
    values = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", **env}
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT,
        env=values,
        capture_output=True,
        text=True,
        timeout=60,
    )


def settings_with(**env) -> subprocess.CompletedProcess:
    code = (
        "import django; django.setup()\n"
        "from django.conf import settings as s\n"
        "print('DEMO', s.DEMO_LOGINS)\n"
        "print('SECURE', s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE)\n"
        "print('CONN', s.DATABASES['default']['CONN_MAX_AGE'])\n"
        "print('PROXY', getattr(s, 'SECURE_PROXY_SSL_HEADER', None))\n"
    )
    return run_python(code, **env)


# --- The secret key ---------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "change-me-to-a-long-random-string",
        "short",
        "django-insecure-" + "x" * 60,
        "a" * 80,
    ],
)
def test_the_app_will_not_start_on_a_weak_key_with_debug_off(key):
    result = settings_with(DEBUG="False", SECRET_KEY=key)

    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr


def test_a_real_key_starts_with_debug_off():
    result = settings_with(DEBUG="False", SECRET_KEY=STRONG_KEY)

    assert result.returncode == 0, result.stderr


def test_a_developers_computer_still_starts_on_a_short_key():
    """Nothing changes for local work: DEBUG on, any key."""
    result = settings_with(DEBUG="True", SECRET_KEY="short")

    assert result.returncode == 0, result.stderr


def test_a_dot_env_saved_with_a_byte_order_mark_still_works(tmp_path):
    """Windows PowerShell 5.1 and some editors start files with one."""
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    for name in ("settings.py", "__init__.py", "urls.py", "wsgi.py"):
        source = PROJECT / "config" / name
        if source.exists():
            (project / "config" / name).write_bytes(source.read_bytes())
    (project / ".env").write_bytes(
        b"\xef\xbb\xbfSECRET_KEY=" + STRONG_KEY.encode() + b"\nDEBUG=False\n"
        b"DATABASE_URL=postgres://x:y@127.0.0.1:5432/z\n"
    )
    env = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY", "DEBUG", "DATABASE_URL")}
    env["PYTHONPATH"] = str(PROJECT)
    copied = project / "config" / "settings.py"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('s', r'{copied}')\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "print('KEY', m.SECRET_KEY[:6], 'DEBUG', m.DEBUG)\n",
        ],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert f"KEY {STRONG_KEY[:6]} DEBUG False" in result.stdout


# --- Settings that only apply with DEBUG off --------------------------------


def test_with_debug_off_cookies_are_https_only():
    out = settings_with(DEBUG="False", SECRET_KEY=STRONG_KEY).stdout

    assert "SECURE True True" in out


def test_with_debug_on_cookies_still_work_over_plain_http():
    out = settings_with(DEBUG="True", SECRET_KEY="short").stdout

    assert "SECURE False False" in out


def test_demo_names_are_off_with_debug_off_whatever_env_says():
    out = settings_with(DEBUG="False", SECRET_KEY=STRONG_KEY, DEMO_LOGINS="True").stdout

    assert "DEMO False" in out


def test_database_connections_are_kept_for_a_minute():
    out = settings_with(DEBUG="False", SECRET_KEY=STRONG_KEY).stdout

    assert "CONN 60" in out


def test_the_https_header_is_trusted_only_when_asked():
    on = settings_with(DEBUG="False", SECRET_KEY=STRONG_KEY, BEHIND_HTTPS_PROXY="True").stdout
    off = settings_with(DEBUG="False", SECRET_KEY=STRONG_KEY, BEHIND_HTTPS_PROXY="False").stdout

    assert "PROXY ('HTTP_X_FORWARDED_PROTO', 'https')" in on
    assert "PROXY None" in off


# --- A reused database connection keeps gyms apart --------------------------


def _role_and_gym():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_user = session_user, current_setting('app.current_gym_id', true)"
        )
        return cursor.fetchone()


@pytest.mark.django_db
def test_a_request_leaves_the_connection_clean_for_the_next(make_gym, sign_in):
    """
    With connections kept open, the next request may use the same one. It
    must not inherit the previous request's gym or restricted role.
    """
    owner = make_gym("Alpha Fitness", "0788000001")
    sign_in(owner).get(reverse("gyms:enter"))

    back_to_normal_user, gym_setting = _role_and_gym()

    assert back_to_normal_user is True
    assert gym_setting in ("", None)


@pytest.mark.django_db
def test_the_next_gym_on_the_same_connection_sees_nothing_of_the_last(make_gym, add_staff):
    from apps.members import services as members
    from apps.members.services import MemberDetails

    alpha = make_gym("Alpha Fitness", "0788000001")
    beta = make_gym("Beta Gym", "0788000002")
    members.register_member(
        by=alpha.assignment, phone="0788111001", details=MemberDetails(full_name="Alpha Only")
    )

    first, second = Client(), Client()
    first.force_login(alpha.user)
    first.get(reverse("gyms:enter"))
    second.force_login(beta.user)
    second.get(reverse("gyms:enter"))
    page = second.get(reverse("frontdesk:people")).content.decode()

    assert "Alpha Only" not in page


# --- Static files with DEBUG off --------------------------------------------


@pytest.fixture
def collected(tmp_path):
    """Run collectstatic into an empty folder, as the setup guide does."""
    root = tmp_path / "staticfiles"
    with override_settings(STATIC_ROOT=root, DEBUG=False):
        call_command("collectstatic", interactive=False, verbosity=0)
        yield root


@pytest.mark.django_db
def test_every_static_file_is_served_with_debug_off(collected):
    """CSS, htmx, the QR scanner, the kiosk script and the fonts."""
    with override_settings(STATIC_ROOT=collected, DEBUG=False):
        client = Client()  # WhiteNoise reads the folder when the client starts
        sources = [p for p in (PROJECT / "static").rglob("*") if p.is_file()]
        sources = [p for p in sources if p.suffix != ".md"]
        assert len(sources) >= 9

        for source in sources:
            path = source.relative_to(PROJECT / "static").as_posix()
            response = client.get(f"/static/{path}")
            assert response.status_code == 200, path
            assert b"".join(response.streaming_content) == source.read_bytes(), path


@pytest.mark.django_db
def test_the_fonts_the_stylesheet_asks_for_are_there(collected):
    css = (collected / "css" / "app.css").read_text()
    wanted = re.findall(r"url\(['\"]?([^'\")]+)['\"]?\)", css)
    assert wanted, "the stylesheet names no fonts"

    with override_settings(STATIC_ROOT=collected, DEBUG=False):
        client = Client()
        for relative in wanted:
            if relative.startswith("data:"):
                continue
            target = os.path.normpath(f"/static/css/{relative}").replace("\\", "/")
            assert client.get(target).status_code == 200, relative


@pytest.mark.django_db
def test_static_files_are_sent_compressed_to_browsers_that_can(collected):
    with override_settings(STATIC_ROOT=collected, DEBUG=False):
        response = Client().get("/static/css/app.css", HTTP_ACCEPT_ENCODING="gzip, br")

    assert response.status_code == 200
    assert response.headers.get("Content-Encoding") in ("gzip", "br")


@pytest.mark.django_db
def test_pages_with_debug_off_link_the_stylesheet_and_htmx(collected, report_gym, sign_in):
    with override_settings(STATIC_ROOT=collected, DEBUG=False):
        response = sign_in(report_gym).get(reverse("dashboard:reports"))
    page = response.content.decode()

    assert response.status_code == 200

    assert "/static/css/app.css" in page
    assert "/static/vendor/htmx.min.js" in page


# --- The web server ---------------------------------------------------------


def _options(**overrides):
    import serve

    values = {
        "SERVE_HOST": "127.0.0.1",
        "SERVE_PORT": 8100,
        "SERVE_THREADS": 8,
        "BEHIND_HTTPS_PROXY": False,
        **overrides,
    }

    class Values:
        pass

    for name, value in values.items():
        setattr(Values, name, value)
    return serve.waitress_options(Values)


def test_the_server_listens_on_this_machine_at_8100_by_default():
    options = _options()

    assert (options["host"], options["port"], options["threads"]) == ("127.0.0.1", 8100, 8)
    assert "trusted_proxy" not in options


def _scheme_seen(options, *, remote, forwarded):
    """What scheme the app would see for one request, through waitress's own filter."""
    from waitress.proxy_headers import proxy_headers_middleware

    seen = {}

    def app(environ, start_response):
        seen["scheme"] = environ["wsgi.url_scheme"]
        seen["header"] = environ.get("HTTP_X_FORWARDED_PROTO")
        start_response("200 OK", [])
        return [b""]

    wrapped = proxy_headers_middleware(
        app,
        trusted_proxy=options.get("trusted_proxy"),
        trusted_proxy_count=options.get("trusted_proxy_count"),
        trusted_proxy_headers=options.get("trusted_proxy_headers"),
        clear_untrusted=True,
    )
    environ = {
        "REMOTE_ADDR": remote,
        "wsgi.url_scheme": "http",
        "HTTP_X_FORWARDED_PROTO": forwarded,
        "SERVER_NAME": "127.0.0.1",
        "SERVER_PORT": "8100",
    }
    wrapped(environ, lambda *a: None)
    return seen


def test_behind_the_tunnel_a_request_is_seen_as_https():
    options = _options(BEHIND_HTTPS_PROXY=True)

    seen = _scheme_seen(options, remote="127.0.0.1", forwarded="https")

    assert seen["scheme"] == "https"


def test_without_the_tunnel_setting_a_forged_https_header_is_dropped():
    seen = _scheme_seen(_options(), remote="127.0.0.1", forwarded="https")

    assert seen["scheme"] == "http"
    assert seen["header"] is None


def test_the_https_header_is_not_trusted_from_elsewhere():
    options = _options(BEHIND_HTTPS_PROXY=True)

    seen = _scheme_seen(options, remote="10.0.0.9", forwarded="https")

    assert seen["scheme"] == "http"


def _serve(**env) -> subprocess.CompletedProcess:
    values = {**os.environ, **env}
    return subprocess.run(
        [sys.executable, "serve.py"],
        cwd=PROJECT,
        env=values,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_serve_refuses_debug_mode():
    result = _serve(DEBUG="True", SECRET_KEY=STRONG_KEY)

    assert result.returncode == 1
    assert "DEBUG is True" in result.stderr


def test_serve_refuses_to_listen_beyond_this_machine(tmp_path):
    result = _serve(DEBUG="False", SECRET_KEY=STRONG_KEY, SERVE_HOST="0.0.0.0")

    assert result.returncode == 1
    assert "SERVE_HOST" in result.stderr


def test_serve_refuses_before_collectstatic(tmp_path):
    result = _serve(DEBUG="False", SECRET_KEY=STRONG_KEY, STATIC_ROOT=str(tmp_path / "empty"))

    assert result.returncode == 1
    assert "collectstatic" in result.stderr


# --- The error log ----------------------------------------------------------


def test_errors_are_written_to_the_log_folder(tmp_path):
    code = (
        "import django; django.setup()\n"
        "import logging\n"
        "logging.getLogger('django.request').error('Something broke on a page')\n"
        "logging.getLogger('apps.anything').warning('A warning from the app')\n"
        "logging.getLogger('apps.anything').info('Routine detail, not kept')\n"
    )
    result = run_python(code, DEBUG="False", SECRET_KEY=STRONG_KEY, LOG_DIR=str(tmp_path))
    assert result.returncode == 0, result.stderr

    written = (tmp_path / "gymos-errors.log").read_text(encoding="utf-8")

    assert "Something broke on a page" in written
    assert "A warning from the app" in written
    assert "Routine detail" not in written


def test_without_a_log_folder_errors_only_go_to_the_console():
    """A developer's computer, as before: no file handler at all."""
    result = run_python(
        "import django; django.setup()\n"
        "from django.conf import settings as s\n"
        "print('HANDLERS', sorted(s.LOGGING['handlers']))\n",
        DEBUG="True",
        SECRET_KEY="short",
        LOG_DIR="",
    )

    assert "HANDLERS ['console']" in result.stdout


# --- Big files, a few at a time ---------------------------------------------


@pytest.fixture
def report_gym(make_gym):
    owner = make_gym("Imbaraga Fitness", "0788000001")
    modules.enable_module(gym=owner.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=owner.gym, code=ATTENDANCE_ACCESS)
    return owner


@pytest.mark.django_db
@override_settings(HEAVY_FILES_AT_ONCE=1, HEAVY_FILES_WAIT_SECONDS=0)
def test_when_the_slots_are_full_the_download_asks_to_try_again(report_gym, sign_in):
    client = sign_in(report_gym)
    slots = heavy._get_slots()
    assert slots.acquire(timeout=1)
    try:
        response = client.get(reverse("dashboard:report_download", args=["pdf"]))
    finally:
        slots.release()

    assert response.status_code == 503
    assert response["Retry-After"] == "60"
    assert "try the download again in a minute" in response.content.decode()


@pytest.mark.django_db
@override_settings(HEAVY_FILES_AT_ONCE=1, HEAVY_FILES_WAIT_SECONDS=0)
def test_once_a_slot_is_free_the_download_works(report_gym, sign_in):
    response = sign_in(report_gym).get(reverse("dashboard:report_download", args=["xlsx"]))

    assert response.status_code == 200


@override_settings(HEAVY_FILES_AT_ONCE=1, HEAVY_FILES_WAIT_SECONDS=0)
def test_a_failed_file_gives_its_slot_back():
    with pytest.raises(ValueError), heavy.big_file():
        raise ValueError("the file could not be built")

    with heavy.big_file():
        pass  # would raise Busy if the slot had not come back


@override_settings(HEAVY_FILES_AT_ONCE=2, HEAVY_FILES_WAIT_SECONDS=0)
def test_no_more_than_the_allowance_build_at_once():
    inside = threading.Barrier(3, timeout=5)
    leave = threading.Event()
    outcomes = []

    def build():
        try:
            with heavy.big_file():
                outcomes.append("built")
                inside.wait()
                leave.wait(5)
        except heavy.Busy:
            outcomes.append("busy")

    workers = [threading.Thread(target=build) for _ in range(2)]
    for worker in workers:
        worker.start()
    inside.wait()  # both are inside
    try:
        with heavy.big_file():
            outcomes.append("third built")
    except heavy.Busy:
        outcomes.append("third busy")
    leave.set()
    for worker in workers:
        worker.join()

    assert outcomes.count("built") == 2
    assert "third busy" in outcomes
