#!/bin/sh
set -e

jq -cn --arg url "${VITE_API_BASE_URL:-/api/v1}" '{apiBaseUrl: $url}' \
    > /usr/share/nginx/html/runtime-config.json

exec "$@"
