FROM debian:trixie-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       nginx-full \
       libnginx-mod-http-geoip2 \
       gettext-base \
       ca-certificates \
       curl \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/nginx/sites-enabled/default

COPY nginx.conf /etc/nginx/nginx.conf
COPY templates/ /etc/nginx/templates/
COPY snippets/ /etc/nginx/snippets/
COPY entrypoint.sh /entrypoint.sh

RUN chmod 0755 /entrypoint.sh \
    && mkdir -p /etc/nginx/conf.d /etc/nginx/snippets /var/www/certbot /app/staticfiles

EXPOSE 80 443
ENTRYPOINT ["/entrypoint.sh"]
