FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=config.settings.production

WORKDIR /app

RUN groupadd --system animorax \
    && useradd --system --gid animorax --home-dir /app animorax

COPY requirements /app/requirements
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential default-libmysqlclient-dev default-mysql-client postgresql-client pkg-config \
    && python -m pip install --no-cache-dir -r requirements/production.txt \
    && apt-get purge -y --auto-remove build-essential pkg-config \
    && rm -rf /var/lib/apt/lists/*

COPY . /app
RUN mkdir -p .installation private_media
RUN DJANGO_SETTINGS_MODULE=config.settings.development \
    python manage.py collectstatic --noinput \
    && chown -R animorax:animorax /app

USER animorax

EXPOSE 8000

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "1", "--worker-class", "gthread", "--threads", "4", "--timeout", "60", "--access-logfile", "-", "--error-logfile", "-"]
