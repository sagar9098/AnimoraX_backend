"""Database-owned coordination for the two supported engines."""

import hashlib
from contextlib import contextmanager

from django.db import connection


def row_lock_options():
    # PostgreSQL rejects FOR UPDATE on nullable joined rows. Lock the selected
    # model; business services acquire their mutable inventory/payment rows separately.
    return {"of": ("self",)} if connection.vendor == "postgresql" else {}


@contextmanager
def advisory_lock(name):
    if connection.vendor == "postgresql":
        key = int.from_bytes(
            hashlib.sha256(name.encode()).digest()[:8], "big", signed=True
        )
        acquire, release = (
            "SELECT pg_try_advisory_lock(%s)",
            "SELECT pg_advisory_unlock(%s)",
        )
    else:
        key = name
        acquire, release = "SELECT GET_LOCK(%s, 0)", "SELECT RELEASE_LOCK(%s)"
    with connection.cursor() as cursor:
        cursor.execute(acquire, [key])
        acquired = bool(cursor.fetchone()[0])
    try:
        yield acquired
    finally:
        if acquired:
            with connection.cursor() as cursor:
                cursor.execute(release, [key])
