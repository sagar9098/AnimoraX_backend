#!/bin/sh
set -eu

# Single-instance Render startup without shell quoting in the Docker Command.
# Multiple replicas should run migrations separately through a release job.
cd /app
python manage.py migrate --noinput
# Optional --rotate replaces a lost/expired key only on an unfinished store.
python manage.py prepare_installation --if-new "$@"
exec gunicorn config.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --workers "${WEB_CONCURRENCY:-1}" \
    --worker-class gthread \
    --threads "${GUNICORN_THREADS:-4}" \
    --timeout 60 \
    --access-logfile - \
    --error-logfile -
