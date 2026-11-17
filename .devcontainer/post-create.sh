#!/usr/bin/env bash
# Runs once after the dev container is created: install dependencies, give
# Django a secret key in the git-ignored .env, and create the tables.
set -euo pipefail
cd "$(dirname "$0")/.."

pip install --disable-pip-version-check -r requirements.txt

python - <<'PY'
import pathlib
import secrets

env = pathlib.Path(".env")
lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
keys = [line.split("=", 1)[1] for line in lines if line.startswith("DJANGO_SECRET_KEY=")]
if not keys or not keys[-1] or keys[-1].startswith("replace-with-"):
    lines = [line for line in lines if not line.startswith("DJANGO_SECRET_KEY=")]
    lines.insert(0, f"DJANGO_SECRET_KEY={secrets.token_urlsafe(50)}")
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY

python manage.py migrate --noinput
python manage.py check --database default
