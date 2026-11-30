#!/bin/sh
set -eu
mkdir -p backups
umask 077
docker compose exec -T db pg_dump -U formation -d formation -Fc > "backups/formation-$(date +%Y%m%d-%H%M%S).dump"
