#!/bin/sh
# Tries the update with made-up accounts: old Keycloak and PostgreSQL → dump → new PostgreSQL → our new image.
# usage: sh test/run.sh [image]     without an image it builds one. Needs docker and python3.
# After an update of the server, set OLD_KEYCLOAK, OLD_APPLE and OLD_POSTGRES to what runs there.
set -e
cd "$(dirname "$0")/.."
OLD_KEYCLOAK="${OLD_KEYCLOAK:-quay.io/keycloak/keycloak:22.0.1}"
OLD_APPLE="${OLD_APPLE:-1.8.0}"
OLD_POSTGRES="${OLD_POSTGRES:-postgres:15}"
NEW_POSTGRES="${NEW_POSTGRES:-postgres:17}"
PORT="${PORT:-18090}"
IMAGE="$1"
[ -n "$IMAGE" ] || { IMAGE=sr-keycloak-test; docker build -t "$IMAGE" .; }

TMP=$(mktemp -d)
N=sr-kc-test
clean() { docker rm -f $N-old $N-new $N-pgold $N-pgnew >/dev/null 2>&1 || true; docker network rm $N >/dev/null 2>&1 || true; rm -rf "$TMP"; }
trap 'code=$?; [ $code = 0 ] || docker logs --tail 40 $N-new 2>&1 || true; clean; exit $code' EXIT
docker network create $N >/dev/null

postgres() { # name, image
  docker run -d --name "$1" --network $N -e POSTGRES_USER=keycloak -e POSTGRES_PASSWORD=test -e POSTGRES_DB=keycloak "$2" >/dev/null
  until docker exec "$1" pg_isready -h 127.0.0.1 -U keycloak >/dev/null 2>&1; do sleep 1; done
}
curl -sSfL -o "$TMP/apple.jar" "https://github.com/klausbetz/apple-identity-provider-keycloak/releases/download/$OLD_APPLE/apple-identity-provider-$OLD_APPLE.jar"
chmod 755 "$TMP"; chmod 644 "$TMP/apple.jar"
postgres $N-pgold "$OLD_POSTGRES"
docker run -d --name $N-old --network $N -p "127.0.0.1:$PORT:8080" -v "$TMP/apple.jar:/opt/keycloak/providers/apple.jar:ro" \
  -e KC_DB=postgres -e "KC_DB_URL=jdbc:postgresql://$N-pgold:5432/keycloak" -e KC_DB_USERNAME=keycloak -e KC_DB_PASSWORD=test \
  -e KEYCLOAK_ADMIN=admin -e KEYCLOAK_ADMIN_PASSWORD=admin "$OLD_KEYCLOAK" start-dev >/dev/null
STATE="$TMP/state.json" python3 test/check.py prepare "http://localhost:$PORT"

docker stop $N-old >/dev/null
postgres $N-pgnew "$NEW_POSTGRES"
docker exec $N-pgold pg_dump -U keycloak -Fc keycloak > "$TMP/dump"
docker exec -i $N-pgnew pg_restore -U keycloak -d keycloak --no-owner --exit-on-error < "$TMP/dump"
docker run -d --name $N-new --network $N -p "127.0.0.1:$PORT:8080" \
  -e "KC_DB_URL=jdbc:postgresql://$N-pgnew:5432/keycloak" -e KC_DB_USERNAME=keycloak -e KC_DB_PASSWORD=test \
  -e "KC_HOSTNAME=http://localhost:$PORT" -e KC_HTTP_ENABLED=true -e KC_PROXY_HEADERS=xforwarded "$IMAGE" >/dev/null
STATE="$TMP/state.json" python3 test/check.py verify "http://localhost:$PORT"
