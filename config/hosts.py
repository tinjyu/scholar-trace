"""Which database and HTTP hosts the settings accept.

By default ScholarTrace only talks to PostgreSQL on the local machine and only
answers requests addressed to localhost. Docker Compose and GitHub Codespaces
need two exceptions, enabled together by ``SCHOLAR_TRACE_ALLOW_CONTAINER_HOSTS=1``:

- the database may be the compose service ``db``;
- requests forwarded through ``*.app.github.dev`` (Codespaces port forwarding)
  are accepted, including their CSRF ``Origin``.
"""

from __future__ import annotations

from collections.abc import Mapping

LOCAL_DB_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
CONTAINER_DB_HOSTS = frozenset({"db"})
LOCAL_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]")
CODESPACES_HOST = ".app.github.dev"
CODESPACES_ORIGIN = "https://*.app.github.dev"
FLAG = "SCHOLAR_TRACE_ALLOW_CONTAINER_HOSTS"


def container_hosts_enabled(environ: Mapping[str, str]) -> bool:
    return environ.get(FLAG, "").strip().lower() in {"1", "true", "yes"}


def db_host_allowed(host: str, environ: Mapping[str, str]) -> bool:
    if host in LOCAL_DB_HOSTS:
        return True
    return container_hosts_enabled(environ) and host in CONTAINER_DB_HOSTS


def allowed_hosts(environ: Mapping[str, str]) -> list[str]:
    hosts = list(LOCAL_ALLOWED_HOSTS)
    if container_hosts_enabled(environ):
        hosts.append(CODESPACES_HOST)
    return hosts


def csrf_trusted_origins(environ: Mapping[str, str]) -> list[str]:
    return [CODESPACES_ORIGIN] if container_hosts_enabled(environ) else []
