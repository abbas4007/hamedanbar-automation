#!/bin/sh
set -eu

: "${DOMAIN:?DOMAIN must be set in .env.production}"

GEOIP_DB="/usr/share/GeoIP/GeoLite2-Country.mmdb"
WAIT_SECONDS=600
ELAPSED=0

while [ ! -s "$GEOIP_DB" ] && [ "$ELAPSED" -lt "$WAIT_SECONDS" ]; do
    echo "Waiting for GeoLite2 Country database... (${ELAPSED}s/${WAIT_SECONDS}s)"
    sleep 5
    ELAPSED=$((ELAPSED + 5))
done

if [ ! -s "$GEOIP_DB" ]; then
    echo "FATAL: GeoLite2 database is missing; refusing to start without country filtering." >&2
    exit 1
fi

CERT="/etc/letsencrypt/live/${DOMAIN}/fullchain.pem"
KEY="/etc/letsencrypt/live/${DOMAIN}/privkey.pem"

if [ -s "$CERT" ] && [ -s "$KEY" ]; then
    echo "TLS certificate found; enabling HTTPS site configuration."
    envsubst '${DOMAIN}' < /etc/nginx/templates/site-tls.conf.template > /etc/nginx/conf.d/default.conf
else
    echo "TLS certificate not found; starting HTTP-only ACME bootstrap mode (application routes return 503)."
    envsubst '${DOMAIN}' < /etc/nginx/templates/site-bootstrap.conf.template > /etc/nginx/conf.d/default.conf
fi

nginx -t
exec nginx -g 'daemon off;'
