#!/bin/bash
set -e

echo "Preparing host data directory ..."
# Bind mount source must exist before compose runs; postgres (uid 999 in the
# container) owns the files inside it after initdb.
mkdir -p /opt/kaya/main-srv/db/pg_data
mkdir -p /opt/kaya/main-srv/db/qdrant_data
mkdir -p /opt/kaya/main-srv/db/qdrant_snapshots

echo "Starting PostgreSQL and Qdrant in Docker..."
docker compose -p kaya --env-file /opt/kaya/.env -f /opt/kaya/main-srv/configs/docker-compose.yaml up -d

echo "Waiting for services to be ready..."

# Wait for PostgreSQL
echo -n "  PostgreSQL: "
for i in $(seq 1 60); do
    if docker exec kaya_db_postgres pg_isready -U kaya -d kaya_db_postgres &>/dev/null \
       && docker exec kaya_db_postgres psql -U kaya -d kaya_db_postgres -c 'SELECT 1' &>/dev/null; then
        echo " ready"
        break
    fi
    echo -n "."; sleep 1
    [ "$i" -eq 60 ] && { echo " TIMEOUT"; docker logs --tail 30 kaya_db_postgres; exit 1; }
done

# Wait for Qdrant (check HTTP endpoint)
echo -n "  Qdrant: "
for i in $(seq 1 60); do
    if curl -s -f http://localhost:6333/healthz &>/dev/null; then
        echo " ready"
        break
    fi
    echo -n "."; sleep 1
    [ "$i" -eq 60 ] && { echo " TIMEOUT"; docker logs --tail 30 kaya_db_qdrant; exit 1; }
done

echo "Status check:"
docker ps --filter name=kaya_db_postgres --format "table {{.Names}}\t{{.Status}}"
docker ps --filter name=kaya_db_qdrant --format "table {{.Names}}\t{{.Status}}"

echo "Logs (last 20 lines):"
docker logs --tail 20 kaya_db_postgres
docker logs --tail 20 kaya_db_qdrant

printf '\033[0m\n'
echo "Done. PostgreSQL container: kaya_db_postgres. Qdrant container: kaya_db_qdrant"

