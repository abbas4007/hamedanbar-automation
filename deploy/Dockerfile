FROM public.ecr.aws/docker/library/python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libpq5 curl \
       libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
COPY deploy/requirements-production.txt /app/deploy/requirements-production.txt
RUN python -m pip install --upgrade pip \
    && pip install -r /app/requirements.txt \
    && pip install -r /app/deploy/requirements-production.txt

COPY . /app

RUN groupadd --system --gid 10001 django \
    && useradd --system --uid 10001 --gid django --home-dir /app --shell /usr/sbin/nologin django \
    && mkdir -p /app/staticfiles /app/media /srv/private_media /srv/private_imports \
    && chown -R django:django /app/staticfiles /app/media /srv/private_media /srv/private_imports \
    && chmod 0755 /app/staticfiles /app/media \
    && chmod 0700 /srv/private_media /srv/private_imports

USER 10001:10001

EXPOSE 8000

CMD ["gunicorn", "hmdbareblagh.wsgi:application", "--config", "deploy/gunicorn.conf.py"]
