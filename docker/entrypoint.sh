#!/bin/sh
# Container entrypoint: make sure a secret key exists, apply migrations, then
# run the given command (runserver by default).
set -eu

case "${DJANGO_SECRET_KEY:-}" in
  "" | replace-with-*)
    DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(50))')"
    export DJANGO_SECRET_KEY
    ;;
esac

python manage.py migrate --noinput
exec "$@"
