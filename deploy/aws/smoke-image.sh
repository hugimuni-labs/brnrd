#!/usr/bin/env bash
# Exercise the exact image entrypoints on an internal Docker network.
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
scratch=$(mktemp -d)
network=brnrd-aws-smoke
db=brnrd-aws-smoke-db
backend=brnrd-aws-smoke-backend
shadow=brnrd-aws-smoke-shadow
host=fixture.abc.eu-west-3.rds.amazonaws.com

cleanup() {
  result=$?
  if (( result != 0 )); then
    for container in "$db" "$backend" "$shadow"; do
      docker logs "$container" 2>&1 || true
    done
  fi
  docker rm -f "$shadow" "$backend" "$db" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
  rm -rf "$scratch"
}
trap cleanup EXIT

cd "$root"
docker build --build-arg "BRNRD_BUILD_COMMIT=$(git rev-parse HEAD)" -t brnrd-aws-smoke:base .
openssl req -x509 -nodes -newkey rsa:2048 -days 1 -subj "/CN=$host" \
  -addext "subjectAltName=DNS:$host" -keyout "$scratch/server.key" \
  -out "$scratch/eu-west-3-bundle.pem" 2>/dev/null
chmod 644 "$scratch/eu-west-3-bundle.pem"
cp deploy/aws/{Dockerfile,start.py} "$scratch/"
docker build --build-arg BASE_IMAGE=brnrd-aws-smoke:base -t brnrd-aws-smoke:wrapper "$scratch"

# Fetch before attaching to the internal network. Only synthetic passwords and data enter it.
docker pull postgres:17-bookworm
docker network create --internal "$network" >/dev/null
docker run -d --name "$db" --network "$network" --network-alias "$host" \
  -e POSTGRES_PASSWORD=synthetic-admin -v "$scratch:/fixture:ro" postgres:17-bookworm \
  bash -ec 'install -o postgres -g postgres -m 0600 /fixture/server.key /tmp/server.key
    install -o postgres -g postgres -m 0644 /fixture/eu-west-3-bundle.pem /tmp/server.crt
    exec docker-entrypoint.sh postgres -c ssl=on -c ssl_key_file=/tmp/server.key -c ssl_cert_file=/tmp/server.crt' >/dev/null

for attempt in {1..45}; do
  [[ "$(docker inspect --format="{{.State.Running}}" "$db")" == true ]]
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then
    break
  fi
  sleep 2
done
docker exec "$db" pg_isready -h 127.0.0.1 -U postgres
docker exec "$db" psql -v ON_ERROR_STOP=1 -U postgres -c "CREATE ROLE brnrd_app LOGIN PASSWORD 'synthetic-app'"
docker exec "$db" createdb -U postgres -O brnrd_app backend
docker exec "$db" createdb -U postgres -O brnrd_app rehearsal

docker run -d --name "$backend" --network "$network" \
  -e "BRNRD_DATABASE_URL=postgresql+psycopg://brnrd_app:synthetic-app@$host/backend" \
  brnrd-aws-smoke:base >/dev/null
docker run -d --name "$shadow" --network "$network" \
  -e BRNRD_AWS_MODE=shadow -e "BRNRD_AWS_DB_HOST=$host" \
  -e "BRNRD_DATABASE_URL=postgresql+psycopg://brnrd_app:synthetic-app@$host/rehearsal" \
  brnrd-aws-smoke:wrapper >/dev/null

probe() {
  docker exec "$1" python -c 'import json, sys, urllib.request
with urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=4) as response:
    assert json.load(response) == {"status": "ok", "service": sys.argv[1]}' "$2"
}

for attempt in {1..45}; do
  if probe "$backend" brnrd >/dev/null 2>&1 && probe "$shadow" brnrd-shadow >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
probe "$backend" brnrd
probe "$shadow" brnrd-shadow
docker stop "$db" >/dev/null
docker exec "$shadow" python -c 'from urllib.error import HTTPError
from urllib.request import urlopen
try:
    urlopen("http://127.0.0.1:8000/healthz", timeout=5)
except HTTPError as error:
    assert error.code == 503
else:
    raise SystemExit("Shadow stayed healthy after PostgreSQL stopped")'
