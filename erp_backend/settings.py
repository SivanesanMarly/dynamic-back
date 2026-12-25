"""
Django settings for erp_backend project.

All secrets and environment-specific values are loaded from a .env file
via python-decouple. Never hardcode credentials here.

See .env.example for required variables.
"""

from pathlib import Path
from datetime import timedelta
from decouple import config, Csv

# ---------------------------------------------------------------------------
# PATHS
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# CORE SECURITY
# ---------------------------------------------------------------------------

# Read from .env — never fall back to a default in production.
# Generate with: python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
SECRET_KEY = config("SECRET_KEY")

# Default False so production is always safe even if .env omits this key.
DEBUG = config("DEBUG", default=False, cast=bool)

# Comma-separated list in .env, e.g.: ALLOWED_HOSTS=api.example.com,localhost
ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="localhost,127.0.0.1", cast=Csv())


# ---------------------------------------------------------------------------
# PRODUCTION SECURITY HEADERS
# These only activate when DEBUG=False so local dev is unaffected.
# ---------------------------------------------------------------------------

if not DEBUG:
    # Force HTTPS and tell browsers to never downgrade for 1 year.
    SECURE_HSTS_SECONDS = 31_536_000            # 1 year
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True                  # allow HSTS preload list submission

    # Redirect every plain HTTP request to HTTPS.
    # Disable if your load-balancer/Nginx handles this (recommended — set to False then).
    SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=True, cast=bool)

    # Cookies must only travel over HTTPS.
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

    # Prevent browsers from sniffing the content-type (MIME-sniffing attack).
    SECURE_CONTENT_TYPE_NOSNIFF = True

    # Enable the browser's built-in XSS filter (legacy browsers).
    SECURE_BROWSER_XSS_FILTER = True

    # Deny this site being embedded in an iframe (clickjacking prevention).
    X_FRAME_OPTIONS = "DENY"

    # Prevent the browser exposing the Referer header to third-party sites.
    SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"


# ---------------------------------------------------------------------------
# APPLICATIONS
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    # Third-party
    "rest_framework",
    "rest_framework.authtoken",
    "rest_framework_simplejwt",
    # Required for token blacklisting on logout / refresh rotation.
    # Run: python manage.py migrate   after adding this.
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "django_filters",

    # Local apps
    "apps.core",
    "apps.companies",
    "apps.users",
    "apps.product",
    "apps.suppliers",
    "apps.purchases",
    "apps.inventory",
    "apps.accounting",
    "apps.attachments",
    "apps.bom",
    "apps.delivery",
    "apps.customers",
    "apps.sales",
    "apps.supplier_rates",
    "apps.customer_rates",
    "apps.production",
    "apps.jobwork",
]


# ---------------------------------------------------------------------------
# MIDDLEWARE
# CorsMiddleware must be first so preflight OPTIONS requests are handled
# before any authentication or CSRF check runs.
# ---------------------------------------------------------------------------

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Reads X-Company-ID header and attaches request.company for multi-tenancy.
    "apps.core.middleware.company.CompanyMiddleware",
]


# ---------------------------------------------------------------------------
# DATABASE
# ---------------------------------------------------------------------------

DB_ENGINE = config("DB_ENGINE", default="mysql").lower()

if DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": config("DB_NAME", default=str(BASE_DIR / "db.sqlite3")),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": config("DB_NAME"),
            "USER": config("DB_USER"),
            "PASSWORD": config("DB_PASSWORD"),
            "HOST": config("DB_HOST", default="localhost"),
            "PORT": config("DB_PORT", default="3306"),
            "OPTIONS": {
                # utf8mb4 supports full Unicode including emoji.
                "charset": "utf8mb4",
                # Abort instead of silently truncating on connect timeout.
                "connect_timeout": 10,
            },
            # Keep DB connections alive for 60 s between requests (reduces TCP overhead).
            # Set to 0 if using a connection pooler like PgBouncer/ProxySQL.
            "CONN_MAX_AGE": config("DB_CONN_MAX_AGE", default=60, cast=int),
        }
    }


# ---------------------------------------------------------------------------
# AUTHENTICATION
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = "users.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# ---------------------------------------------------------------------------
# JWT (SimpleJWT)
# ---------------------------------------------------------------------------

SIMPLE_JWT = {
    # Short-lived access tokens limit the damage window if a token is stolen.
    # The frontend silently refreshes using the longer-lived refresh token.
    "ACCESS_TOKEN_LIFETIME": timedelta(
        minutes=config("JWT_ACCESS_MINUTES", default=30, cast=int)
    ),
    # Refresh tokens live longer but rotate on every use (see below).
    "REFRESH_TOKEN_LIFETIME": timedelta(
        days=config("JWT_REFRESH_DAYS", default=7, cast=int)
    ),
    # Issue a brand-new refresh token on every /api/users/refresh/ call …
    "ROTATE_REFRESH_TOKENS": True,
    # … and immediately blacklist the old one so it can't be reused.
    # Requires 'rest_framework_simplejwt.token_blacklist' in INSTALLED_APPS.
    "BLACKLIST_AFTER_ROTATION": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": config("SECRET_KEY"),
    # Include the token type ("access" / "refresh") in every token.
    "AUTH_HEADER_TYPES": ("Bearer",),
}


# ---------------------------------------------------------------------------
# DJANGO REST FRAMEWORK
# ---------------------------------------------------------------------------

REST_FRAMEWORK = {
    # Every endpoint requires a valid JWT by default.
    # Views that must be public (login, refresh) override this with AllowAny.
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # JWT first — the primary auth mechanism for the SPA frontend.
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        # Session auth kept for the Django admin panel.
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    # Default pagination for all list endpoints.
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.BasePagination",
    "PAGE_SIZE": 10,
}


# ---------------------------------------------------------------------------
# CORS  (Cross-Origin Resource Sharing)
# Controls which frontend origins may call the API.
# ---------------------------------------------------------------------------

# Comma-separated list in .env:
#   CORS_ALLOWED_ORIGINS=https://purchase.dynamicfasteners.co.in,http://localhost:3000
CORS_ALLOWED_ORIGINS = config(
    "CORS_ALLOWED_ORIGINS",
    default="http://localhost:3000",
    cast=Csv(),
)

# Extra request headers the browser is allowed to send.
CORS_ALLOW_HEADERS = [
    "authorization",
    "content-type",
    "x-company-id",      # multi-tenancy header
    "x-requested-with",
]

# Allow cookies / Authorization headers in cross-origin requests.
# Only enable if you actually need cross-origin cookies.
CORS_ALLOW_CREDENTIALS = False


# ---------------------------------------------------------------------------
# CSRF TRUSTED ORIGINS
# Required for POST/PUT/DELETE from the frontend domain in Django 4.0+.
# Must include every origin your frontend runs on.
# ---------------------------------------------------------------------------

# Comma-separated in .env:
#   CSRF_TRUSTED_ORIGINS=https://purchase.dynamicfasteners.co.in,http://localhost:3000
CSRF_TRUSTED_ORIGINS = config(
    "CSRF_TRUSTED_ORIGINS",
    default="http://localhost:3000",
    cast=Csv(),
)


# ---------------------------------------------------------------------------
# URL ROUTING
# ---------------------------------------------------------------------------

ROOT_URLCONF = "erp_backend.urls"

WSGI_APPLICATION = "erp_backend.wsgi.application"


# ---------------------------------------------------------------------------
# TEMPLATES
# ---------------------------------------------------------------------------

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # BASE_DIR/templates/ is searched first — put po_email.html here.
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]


# ---------------------------------------------------------------------------
# INTERNATIONALIZATION
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "en-us"

# Use IST so all auto_now/auto_now_add timestamps match the business timezone.
# The database still stores in UTC; Django converts on read.
TIME_ZONE = "Asia/Kolkata"

USE_I18N = True
USE_TZ = True       # always keep True — stores UTC in DB, displays in TIME_ZONE


# ---------------------------------------------------------------------------
# STATIC & MEDIA FILES
# ---------------------------------------------------------------------------

STATIC_URL = "/static/"
# collectstatic writes here; Nginx serves from this path.
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ---------------------------------------------------------------------------
# EMAIL  (SMTP)
# ---------------------------------------------------------------------------

EMAIL_BACKEND = config(
    "EMAIL_BACKEND",
    # Use console backend locally by setting EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
    default="django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = config("EMAIL_HOST")
EMAIL_PORT = config("EMAIL_PORT", cast=int)
EMAIL_USE_TLS = config("EMAIL_USE_TLS", cast=bool)
EMAIL_USE_SSL = config("EMAIL_USE_SSL", cast=bool)
EMAIL_HOST_USER = config("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD")
# Single authoritative source — not overwritten anywhere below.
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL")


# ---------------------------------------------------------------------------
# LOGGING
# Writes WARNING+ to a rotating file and INFO+ from app code to console.
# The logs/ directory must exist on the server (created by deploy script).
# ---------------------------------------------------------------------------

LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)   # auto-create so the app starts cleanly

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {process:d} {thread:d} {message}",
            "style": "{",
        },
        "simple": {
            "format": "{levelname} {asctime} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": LOGS_DIR / "django.log",
            "maxBytes": 10 * 1024 * 1024,   # 10 MB per file
            "backupCount": 5,                # keep 5 rotated files
            "formatter": "verbose",
            "level": "WARNING",
        },
    },
    "root": {
        # Catch-all: WARNING and above go to both console and file.
        "handlers": ["console", "file"],
        "level": "WARNING",
    },
    "loggers": {
        # App-level logger: INFO and above (so logger.info() calls appear in dev).
        "apps": {
            "handlers": ["console", "file"],
            "level": "INFO",
            "propagate": False,
        },
        # Silence noisy third-party loggers in production.
        "django.security.DisallowedHost": {
            "handlers": [],
            "propagate": False,
        },
    },
}


# ---------------------------------------------------------------------------
# REDIS CACHE
# Used as both the Django cache backend and the Celery broker/result backend.
# In development, Redis is optional — omit REDIS_URL and the app falls back
# to the in-memory dummy cache (no caching, no async tasks).
# ---------------------------------------------------------------------------

REDIS_URL = config("REDIS_URL", default="redis://127.0.0.1:6379/0")

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            # Don't raise on Redis unavailability — fall through to no-cache.
            "IGNORE_EXCEPTIONS": True,
        },
        # Cache keys are namespaced to avoid collisions with Celery.
        "KEY_PREFIX": "erp",
        # Default TTL: 5 minutes.  Override per-view with timeout= argument.
        "TIMEOUT": 300,
    }
}


# ---------------------------------------------------------------------------
# CELERY
# Async task queue for slow operations (email sending, export generation).
# ---------------------------------------------------------------------------

CELERY_BROKER_URL = config("CELERY_BROKER_URL", default=REDIS_URL)
CELERY_RESULT_BACKEND = config("CELERY_RESULT_BACKEND", default=REDIS_URL)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
# Automatically discover tasks in every INSTALLED_APP's tasks.py module.
CELERY_TASK_ALWAYS_EAGER = config("CELERY_TASK_ALWAYS_EAGER", default=False, cast=bool)
