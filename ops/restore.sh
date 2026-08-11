#!/usr/bin/env sh
set -eu

if [ "$#" -ne 2 ]; then
  echo "usage: restore.sh BACKUP TARGET" >&2
  exit 2
fi

cd "$(dirname "$0")/.."
python manage.py verify_database_backup --backup "$1"
python manage.py restore_database --backup "$1" --target "$2" --confirm RESTORE
