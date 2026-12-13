#!/usr/bin/env bash
set -euo pipefail

if (( $# > 1 )); then echo "Usage: bash scripts/run-native.sh [new-output-directory]" >&2; exit 2; fi
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
for exe in initdb pg_ctl psql pg_dump pg_restore createdb dropdb; do
  if ! command -v "$exe" >/dev/null; then echo "Missing PostgreSQL binary: $exe" >&2; exit 1; fi
done
run_id="$(python3 -c 'from uuid import uuid4; print(uuid4().hex[:12])')"
output="${1:-artifacts/restoreproof-native-$run_id}"
if [[ -e "$output" || -L "$output" ]]; then echo "Output already exists: $output" >&2; exit 2; fi
cluster="$(mktemp -d)"
port="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
export PGPASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
cleanup() {
  if [[ -f "$cluster/data/postmaster.pid" ]]; then
    if ! pg_ctl -D "$cluster/data" -m fast -w stop >/dev/null 2>&1; then
      echo "Could not stop temporary PostgreSQL; retained $cluster" >&2
      return
    fi
  fi
  rm -rf -- "$cluster"
}
trap cleanup EXIT
initdb -D "$cluster/data" --auth-local=reject --auth-host=scram-sha-256 -U restoreproof \
  --pwfile=<(printf '%s\n' "$PGPASSWORD") --no-locale --encoding=UTF8 >/dev/null
if ! pg_ctl -D "$cluster/data" -l "$cluster/server.log" \
    -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories='' -p $port" -w start >/dev/null; then
  cat "$cluster/server.log" >&2
  exit 1
fi
# Copy the per-run password into the only PostgreSQL variable the Python native
# backend accepts. No password is written to the report or to a repository file.
RESTOREPROOF_NATIVE_PASSWORD="$PGPASSWORD" python3 "$root/restoreproof.py" --native --port "$port" --user restoreproof --out "$output"
unset PGPASSWORD
