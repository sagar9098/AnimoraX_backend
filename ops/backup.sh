#!/usr/bin/env sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "usage: backup.sh OUTPUT" >&2
  exit 2
fi

cd "$(dirname "$0")/.."
python manage.py backup_database --output "$1"
python manage.py verify_database_backup --backup "$1"
