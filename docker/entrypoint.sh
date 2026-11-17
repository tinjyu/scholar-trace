#!/bin/sh
# Container entrypoint: make sure Django has a secret key, apply migrations,
# then run the given command (runserver by default). A generated key is kept
# in the container's own /app/.env so `docker compose exec` commands see it too.
set -eu

case "${DJANGO_SECRET_KEY:-}" in
  "" | replace-with-*)
    unset DJANGO_SECRET_KEY
    if ! grep -q '^DJANGO_SECRET_KEY=' .env 2>/dev/null; then
      python -c 'import secrets; print("DJANGO_SECRET_KEY=" + secrets.token_urlsafe(50))' >> .env
    fi
    ;;
esac

python manage.py migrate --noinput
exec "$@"
