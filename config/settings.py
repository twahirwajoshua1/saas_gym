"""
Settings for the Gym Business Operating System.

Anything that differs between machines (passwords, the secret key, debug mode)
is read from a file called `.env`, which is never saved to Git.
See `.env.example` for the values that are needed.
"""

import io
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

# The project's top folder (the one that contains manage.py).
BASE_DIR = Path(__file__).resolve().parent.parent

# Read the .env file if it exists. A value already set in the environment
# (for example by the Windows service) wins over the file.
env = environ.Env()
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    # "utf-8-sig" drops the invisible byte-order mark that Windows editors and
    # PowerShell 5.1 often put at the start of a file. Left in, it would hide
    # the first setting (usually SECRET_KEY) without saying why.
    environ.Env.read_env(io.StringIO(_env_file.read_text(encoding="utf-8-sig")))


# --- Security ---------------------------------------------------------------

# Debug mode shows detailed error pages. It must be False on any server that
# holds real data, and everything below that says "not DEBUG" is the server.
DEBUG = env.bool("DEBUG", default=False)

# Used by Django to sign sessions and tokens. Must be secret in production.
SECRET_KEY = env("SECRET_KEY")

# The placeholder in .env.example, so a copied example file is never accepted.
_EXAMPLE_SECRET_KEYS = {"change-me-to-a-long-random-string"}


def _refuse_weak_secret_key(key: str) -> None:
    """
    With DEBUG off the app holds real data, so it will not start on a key
    that is short, copied from the example, or Django's own throwaway one.
    The rule is the one `manage.py check --deploy` uses.
    """
    if (
        key in _EXAMPLE_SECRET_KEYS
        or key.startswith("django-insecure-")
        or len(key) < 50
        or len(set(key)) < 5
    ):
        raise ImproperlyConfigured(
            "SECRET_KEY is missing, too short or still the example value, and "
            "DEBUG is False, so the app will not start. Put at least 50 random "
            "characters in .env. Make one with:  "
            'python -c "import secrets; print(secrets.token_urlsafe(50))"'
        )


if not DEBUG:
    _refuse_weak_secret_key(SECRET_KEY)

# The web addresses this application is allowed to answer on.
# On the server: the public name and 127.0.0.1 (for checks on the machine).
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])

# Full addresses (with https://) that forms may be sent from, when the app is
# reached through another address, such as a server's domain or a test tunnel.
# Example: CSRF_TRUSTED_ORIGINS=https://gym.example.rw
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# Set BEHIND_HTTPS_PROXY=True when a web server or tunnel in front of the app
# handles HTTPS (Cloudflare Tunnel on the test server). The app then trusts the
# X-Forwarded-Proto header to know a request arrived over HTTPS. Only safe
# because the app listens on 127.0.0.1, so nobody outside can send that header
# straight to it.
BEHIND_HTTPS_PROXY = env.bool("BEHIND_HTTPS_PROXY", default=False)
if BEHIND_HTTPS_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

if not DEBUG:
    # Sign-in and form cookies only travel over HTTPS.
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # HTTPS itself is Cloudflare's job: the app does not redirect, so a check
    # on the server at http://127.0.0.1:8100 still answers.


# --- Applications -----------------------------------------------------------

# Django's own building blocks.
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

# Our own modules. Each of the nine applications will be added here
# as its own entry when it is built.
LOCAL_APPS = [
    "apps.core",
    "apps.people",
    "apps.accounts",
    "apps.audit",
    "apps.gyms",
    "apps.modules",
    "apps.members",
    "apps.team",
    "apps.billing",
    "apps.classes",
    "apps.places",
    "apps.training",
    "apps.massage",
    "apps.attendance",
    "apps.mobilemoney",
    "apps.sales",
    "apps.shop",
    "apps.corporate",
    "apps.frontdesk",
    "apps.dashboard",
    "apps.api",
    "apps.spreadsheets",
    "apps.memberapp",
    "apps.community",
    "apps.coins",
    "apps.platformadmin",
    # Only adds the create_sample_gyms command.
    "apps.sampledata",
]

INSTALLED_APPS = DJANGO_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves CSS, JavaScript and fonts when DEBUG is off (see Static files).
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # The language each person chose (English, Kinyarwanda, French; decision 0075).
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Runs each request as the restricted database role (tenant isolation, lock 2).
    "apps.core.middleware.DatabaseRoleMiddleware",
    # Sends people whose password was set by someone else to choose their own.
    "apps.accounts.middleware.PasswordChangeRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Turns "the server is busy with big files" into a polite page.
    "apps.core.heavy.BusyMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                # The current gym and the person's role, for navigation.
                "apps.gyms.context.current_gym",
                # Which applications the gym has switched on, for menus.
                "apps.modules.context.enabled_modules",
                # One line about the gym's plan with Gym OS, for owners.
                "apps.dashboard.context.plan_notice",
                "apps.corporate.context.company_counts",
                # Whether a trainer gives massages, for the menu.
                "apps.classes.context.trainer_work",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# --- Database ---------------------------------------------------------------

# PostgreSQL only. The address, name, user and password come from DATABASE_URL
# in the .env file, for example:
#   postgres://gymos:password@localhost:5432/gymos
DATABASES = {
    "default": env.db("DATABASE_URL"),
}
# Keep a database connection open for up to a minute and reuse it, instead of
# opening a new one for every request. Safe with the gym isolation in
# apps/core/tenant_db.py: every request sets who is asking and which gym from
# scratch, and resets (or closes) the connection when it ends.
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True


# --- Login ------------------------------------------------------------------

# Our own user model: people sign in with a phone number.
AUTH_USER_MODEL = "accounts.User"

# Checks the phone number and password, and locks a number after too many
# wrong attempts. Used by our sign-in page and by the platform admin.
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.ThrottledSignInBackend"]

# Short demo names (like "gymowner") on the sign-in page, for demonstrations on
# a developer's own computer. Needs DEBUG=True *and* DEMO_LOGINS=True in .env;
# it can never be on in a real installation. See create_demo_logins.
# Short demo names only ever work with DEBUG on. With DEBUG off this is False
# whatever .env says, and the sign-in code checks DEBUG again itself.
DEMO_LOGINS = DEBUG and env.bool("DEMO_LOGINS", default=False)

# Where to send someone who must sign in first, and where they go afterwards.
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "corporate:start"


# One-time notices such as "Payment recorded." are kept in the signed-in
# person's session, so signing out (or someone else signing in on the same
# computer) throws away any notice that was still waiting to be shown.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"


# Uploads above this size are written to a temporary file instead of memory.
# The import itself refuses files above 5 MB.
FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024


# --- Passwords --------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# --- Language and time ------------------------------------------------------

LANGUAGE_CODE = "en"

# English first; Kinyarwanda and French translated by us and checked by Joshua
# before release (decision 0075).
LANGUAGES = [("en", "English"), ("rw", "Kinyarwanda"), ("fr", "Français")]
LOCALE_PATHS = [BASE_DIR / "locale"]

# Times are stored in the database in UTC and shown to users in Kigali time.
TIME_ZONE = "Africa/Kigali"
USE_I18N = True
USE_TZ = True


# --- Static files (CSS, JavaScript, images) ---------------------------------

STATIC_URL = "static/"

# Our own CSS and JavaScript files live in the project's static/ folder.
STATICFILES_DIRS = [BASE_DIR / "static"]

# Where `python manage.py collectstatic` copies them for the server. With DEBUG
# off, WhiteNoise serves this folder. Run collectstatic after every update.
STATIC_ROOT = env.path("STATIC_ROOT", default=BASE_DIR / "staticfiles")
# The folder exists from the start (empty until collectstatic), so WhiteNoise
# does not warn about it on every start on a developer's computer.
Path(STATIC_ROOT).mkdir(parents=True, exist_ok=True)

# Compressed copies (gzip and brotli) are made at collectstatic. File names are
# not changed, so a forgotten collectstatic shows an old stylesheet rather than
# breaking every page; browsers re-check unchanged names after a minute.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}


# --- The production web server (serve.py) ---------------------------------

# Where `python serve.py` listens. On the test server: 127.0.0.1 only (the
# Cloudflare tunnel connects from the same machine), port 8100 (8000 belongs to
# the other application). `manage.py runserver` ignores these.
SERVE_HOST = env("SERVE_HOST", default="127.0.0.1")
SERVE_PORT = env.int("SERVE_PORT", default=8100)
# Requests handled at the same time. Waiting requests queue up, they are not
# refused.
SERVE_THREADS = env.int("SERVE_THREADS", default=8)


# --- Big files --------------------------------------------------------------

# PDF and Excel reports are built whole in memory: one worst-case PDF takes
# about 370 MB and 40 seconds. Only this many are built at the same moment;
# anybody else waits up to HEAVY_FILES_WAIT_SECONDS, then is asked to try
# again. See apps/core/heavy.py.
HEAVY_FILES_AT_ONCE = env.int("HEAVY_FILES_AT_ONCE", default=2)
HEAVY_FILES_WAIT_SECONDS = env.int("HEAVY_FILES_WAIT_SECONDS", default=15)


# --- Notifications on phones (web push) -------------------------------------

# A key pair made with `python manage.py make_push_keys`, put into the server's
# .env by hand. Without them push is switched off and nothing is sent.
VAPID_PUBLIC_KEY = env("VAPID_PUBLIC_KEY", default="")
VAPID_PRIVATE_KEY = env("VAPID_PRIVATE_KEY", default="")
VAPID_SUBJECT = env("VAPID_SUBJECT", default="")


# --- Error log --------------------------------------------------------------

# Errors are written to a file, so problems can be found on a server with no
# console. Empty LOG_DIR (the default on a developer's computer) means errors
# only go to the console, as before.
LOG_DIR = env("LOG_DIR", default="")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        # Every unhandled error in a request, with its full traceback.
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
    },
}

if LOG_DIR:
    Path(LOG_DIR).mkdir(parents=True, exist_ok=True)
    LOGGING["handlers"]["file"] = {
        # Ten files of 5 MB each, oldest thrown away: the folder never grows
        # past about 50 MB.
        "class": "logging.handlers.RotatingFileHandler",
        "filename": str(Path(LOG_DIR) / "gymos-errors.log"),
        "maxBytes": 5 * 1024 * 1024,
        "backupCount": 10,
        "encoding": "utf-8",
        "formatter": "plain",
        "delay": True,
    }
    LOGGING["root"]["handlers"].append("file")
    LOGGING["loggers"]["django.request"]["handlers"].append("file")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# --- Email -------------------------------------------------------------------

# The mailbox the system sends from. Its login lives only in the server's .env, so it can
# be changed at any time without touching the code. Without a host nothing is sent and the
# admin pages say so. Who receives the report alerts is set in the admin pages, not here.
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default=EMAIL_HOST_USER or "")
# A staff password-reset link works for one hour, and only once.
PASSWORD_RESET_TIMEOUT = 60 * 60


# --- How gyms pay Gym OS (decision 0061) -------------------------------------

# Shown to gym owners on their plan page. Left empty, the page says to ask us.
# Never put a personal phone number in the code: set these in .env only.
GYMOS_PAY_MOMO_NUMBER = env("GYMOS_PAY_MOMO_NUMBER", default="")
GYMOS_PAY_MOMO_NAME = env("GYMOS_PAY_MOMO_NAME", default="")
GYMOS_PAY_BANK = env("GYMOS_PAY_BANK", default="")


# --- Mobile money from the member's phone (decision 0062) -----------------------

# The address people reach this installation at, such as https://gymos.rw. MTN
# tells us at once when a member has paid by calling an address under it; without
# it, the member's page keeps asking MTN or Airtel instead, which also works.
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", default="")

# Locks the backup copies that leave the server (decision 0076). Keep it written down
# OFF the server too: without it the copies cannot be opened.
GYMOS_BACKUP_PASSPHRASE = env("BACKUP_PASSPHRASE", default="")


# --- Exercise videos (decision 0066) -----------------------------------------

# Short looping clips licensed by Gym OS for the exercise library. Kept on the
# server's disk, not in the database; back this folder up with the database.
EXERCISE_VIDEOS_DIR = env.path(
    "EXERCISE_VIDEOS_DIR", default=BASE_DIR / "media" / "exercise-videos"
)
EXERCISE_VIDEO_MAX_BYTES = 20 * 1024 * 1024
