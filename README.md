# RestoreProof

A local PostgreSQL disaster-recovery drill. It proves a backup can recover data, not just produce a dump file.

```text
5 orders seeded → custom-format backup → simulated loss (3 orders)
                                         ↘ restore into separate DB → 5 orders + matching fingerprint
```

## Quick start (WSL / Linux)

Requires Python 3.10+, Docker with Compose v2 and an internet connection for the PostgreSQL image on first run. No cloud account or Python dependencies.

```bash
bash scripts/run-demo.sh
```

Expected terminal output:

```text
PASS | orders 5 -> 3 -> 5 | content SHA-256 matched | pg_restore: ...
Report: artifacts/restoreproof-.../report.json
```

The wrapper starts a disposable, separately named Compose project. It publishes no database port and cleans up its own containers and volumes on exit. The only deleted rows belong to a synthetic database created during the drill. Do not point this lab at a production database.

**Without Docker:** On Linux or WSL with PostgreSQL 16 server and client binaries on PATH, use `bash scripts/run-native.sh`. It starts a fresh, password-protected cluster on a random loopback port, runs the same drill, and stops and removes that cluster. Run as a regular user.

## What counts as a successful recovery?

1. Record a baseline of deterministic sample customer and order data.
2. Create a [custom-format backup](https://www.postgresql.org/docs/16/app-pgdump.html) and write its SHA-256 checksum.
3. Remove two orders from the synthetic source, then verify that only three remain.
4. Check the backup's bytes before running [`pg_restore`](https://www.postgresql.org/docs/16/app-pgrestore.html) in one transaction against a new database.
5. Compare restored counts, order totals and a SHA-256 fingerprint of all seeded customer and order rows. A wrong name or row value fails even if the row counts look right.

Each run keeps `shop.dump`, its checksum, and `report.json` in a fresh ignored artifacts directory. See [a real test report](docs/example-report.json). Reported timing is just the `pg_restore` command on this tiny dataset. It is **not** a production RTO or RPO measurement. The lab does not implement off-site backups, encryption, continuous WAL archiving or point-in-time recovery.

## Checks

```bash
python3 -m unittest discover -s tests -v
```

The tests cover matching restores, missing rows, silently changed values, and a tampered dump. A GitHub Actions workflow is included to run the tests and the Docker Compose drill after the project is pushed.
