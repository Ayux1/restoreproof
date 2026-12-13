#!/usr/bin/env bash
set -euo pipefail

if (( $# > 1 )); then echo "Usage: bash scripts/run-demo.sh [new-output-directory]" >&2; exit 2; fi
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
run_id="$(python3 -c 'from uuid import uuid4; print(uuid4().hex[:12])')"
project="restoreproof-$run_id"
output="${1:-artifacts/$project}"
if [[ -e "$output" || -L "$output" ]]; then echo "Output already exists: $output" >&2; exit 2; fi
docker compose version >/dev/null
export RESTOREPROOF_DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
compose=(docker compose -f "$root/compose.yaml" -p "$project")
cleanup() {
  if ! "${compose[@]}" down -v --remove-orphans >/dev/null; then
    printf 'Cleanup failed for project %s\n' "$project" >&2
  fi
}
trap cleanup EXIT
"${compose[@]}" up -d --wait --wait-timeout 90
python3 "$root/restoreproof.py" --compose-project "$project" --out "$output"
