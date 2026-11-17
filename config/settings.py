"""Local-only Django configuration for the ScholarTrace database layer."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from config import hosts

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def required_env(name):
    value = os.environ.get(name, "")
    if not value or value.startswith("replace-with-"):
        raise ImproperlyConfigured(f"Set {name} in .env; see README.md.")
    return value


SECRET_KEY = required_env("DJANGO_SECRET_KEY")
DEBUG = os.environ.get("DJANGO_DEBUG", "false").lower() == "true"
ALLOWED_HOSTS = hosts.allowed_hosts(os.environ)
CSRF_TRUSTED_ORIGINS = hosts.csrf_trusted_origins(os.environ)

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "apps.storage.apps.StorageConfig",
    "apps.presentation.apps.PresentationConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.presentation.script_middleware.ScriptConversionMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]
STATIC_URL = "/static/"
APPEND_SLASH = False
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

db_host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
if not hosts.db_host_allowed(db_host, os.environ):
    raise ImproperlyConfigured(
        "The first version only connects to local PostgreSQL; set "
        f"{hosts.FLAG}=1 to use the compose service 'db'.")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "scholar_trace"),
        "USER": os.environ.get("POSTGRES_USER", "scholar_trace"),
        "PASSWORD": required_env("POSTGRES_PASSWORD"),
        "HOST": db_host,
        "PORT": os.environ.get("POSTGRES_PORT", "55432"),
        "CONN_MAX_AGE": 60,
        "OPTIONS": {"connect_timeout": 5, "application_name": "scholar_trace"},
    }
}

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Hong_Kong"
USE_I18N = True
USE_TZ = True

# Locally curated guideline rules (rules/*.json).
SCHOLAR_TRACE_RULES_DIR = Path(os.environ.get("SCHOLAR_TRACE_RULES_DIR", BASE_DIR / "rules"))
