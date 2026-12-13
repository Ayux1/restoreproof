from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
SEED = """
CREATE TABLE customers (
  id integer PRIMARY KEY, name text NOT NULL
);
CREATE TABLE orders (
  id integer PRIMARY KEY, customer_id integer NOT NULL REFERENCES customers(id),
  total_cents integer NOT NULL CHECK (total_cents >= 0),
  status text NOT NULL CHECK (status IN ('paid', 'pending'))
);
INSERT INTO customers VALUES (1,'Asha'),(2,'Ravi'),(3,'Meera');
INSERT INTO orders VALUES (101,1,1299,'paid'),(102,1,2599,'paid'),
  (103,2,1999,'pending'),(104,3,4299,'paid'),(105,3,899,'paid');
"""
SNAPSHOT = """
SELECT json_build_object(
  'customers', (SELECT coalesce(json_agg(c ORDER BY id), '[]') FROM customers c),
  'orders', (SELECT coalesce(json_agg(o ORDER BY id), '[]') FROM orders o)
);
"""


class DrillError(Exception):
    pass


def digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def summary(data: dict) -> dict:
    serialized = json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return {
        "customers": len(data["customers"]),
        "orders": len(data["orders"]),
        "total_cents": sum(row["total_cents"] for row in data["orders"]),
        "paid_orders": sum(row["status"] == "paid" for row in data["orders"]),
        "data_sha256": digest(serialized.encode()),
    }


def verify_restored(baseline: dict, restored: dict) -> None:
    if summary(restored) != summary(baseline):
        raise DrillError("Restored contents differ from the recorded baseline.")


def read_verified_backup(archive: Path, expected_sha: str) -> bytes:
    payload = archive.read_bytes()
    if digest(payload) != expected_sha:
        raise DrillError("Backup checksum mismatch; restore refused.")
    return payload


class Postgres:
    def __init__(self, project: str | None, native: bool, port: int, user: str):
        self.prefix = []
        self.connection = ["--no-password"]
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        if native:
            if "RESTOREPROOF_NATIVE_PASSWORD" in os.environ:
                self.env["PGPASSWORD"] = os.environ["RESTOREPROOF_NATIVE_PASSWORD"]
            self.connection += ["--host", "127.0.0.1", "--port", str(port), "--username", user]
        else:
            self.prefix = ["docker", "compose", "-f", str(ROOT / "compose.yaml"),
                           "-p", project, "exec", "-T", "db"]
            self.connection += ["--host", "/var/run/postgresql", "--username", "restoreproof"]

    def run(self, program: str, *args: str, data: bytes | None = None) -> bytes:
        command = self.prefix + [program, *self.connection, *args]
        result = subprocess.run(command, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=self.env, timeout=90, check=False)
        if result.returncode:
            raise DrillError(f"{program} exited {result.returncode}: " +
                             result.stderr.decode(errors="replace").strip())
        return result.stdout

    def sql(self, db: str, sql: str) -> bytes:
        return self.run("psql", "-X", "-qAt", "--set", "ON_ERROR_STOP=1", "--dbname", db,
                        data=sql.encode())

    def snapshot(self, db: str) -> dict:
        return json.loads(self.sql(db, SNAPSHOT))


def run_drill(pg: Postgres, out: Path) -> dict:
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    suffix = uuid4().hex[:12]
    source = f"restoreproof_source_{suffix}"
    recovered = f"restoreproof_target_{suffix}"
    created = []
    try:
        pg.run("createdb", "--maintenance-db=postgres", source)
        created.append(source)
        pg.sql(source, SEED)
        baseline = pg.snapshot(source)
        if summary(baseline)["orders"] != 5:
            raise DrillError("Invalid fixture: expected five orders.")

        archive = out / "shop.dump"
        payload = pg.run("pg_dump", "--format=custom", "--no-owner", "--no-acl", "--dbname", source)
        if not payload.startswith(b"PGDMP"):
            raise DrillError("Expected a nonempty PostgreSQL custom-format archive.")
        archive.write_bytes(payload)
        checksum = digest(payload)
        (out / "shop.dump.sha256").write_text(f"{checksum}  {archive.name}\n", encoding="utf-8")
        del payload

        # The only database mutated here was created and seeded by this execution.
        pg.sql(source, "DELETE FROM orders WHERE id IN (102, 105);")
        incident = pg.snapshot(source)
        if summary(incident)["orders"] != 3 or incident == baseline:
            raise DrillError("The simulated data-loss case did not remove exactly two orders.")

        pg.run("createdb", "--maintenance-db=postgres", recovered)
        created.append(recovered)
        verified = read_verified_backup(archive, checksum)
        started = time.perf_counter()
        pg.run("pg_restore", "--exit-on-error", "--single-transaction", "--no-owner",
               "--no-acl", "--dbname", recovered, data=verified)
        elapsed = time.perf_counter() - started
        restored = pg.snapshot(recovered)
        verify_restored(baseline, restored)

        report = {
            "status": "PASS", "postgres_version": pg.sql("postgres", "SHOW server_version;").decode().strip(),
            "baseline": summary(baseline), "incident": summary(incident),
            "restored": summary(restored),
            "archive": {"name": archive.name, "size_bytes": archive.stat().st_size, "sha256": checksum},
            "restore_seconds": round(elapsed, 6),
            "restore_time_scope": "pg_restore only; excludes database creation and verification",
            "scope": "Synthetic local fixture; not a production RTO or RPO claim",
        }
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        for db in reversed(created):
            try:
                pg.run("dropdb", "--maintenance-db=postgres", db)
            except (DrillError, OSError, subprocess.TimeoutExpired) as exc:
                print(f"Cleanup warning ({db}): {exc}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a PostgreSQL recovery drill on synthetic data.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--compose-project")
    target.add_argument("--native", action="store_true", help="Connect only to 127.0.0.1 for a disposable local cluster")
    parser.add_argument("--port", type=int, default=5432, help="Loopback TCP port in native mode")
    parser.add_argument("--user", default=os.environ.get("USER", "postgres"))
    parser.add_argument("--out", required=True, type=Path, help="A new output directory")
    args = parser.parse_args()
    if args.compose_project and not re.fullmatch(r"restoreproof-[0-9a-z-]+", args.compose_project):
        parser.error("Project name must start with restoreproof-. Use the provided wrapper.")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    try:
        backend = Postgres(args.compose_project, args.native, args.port, args.user)
        report = run_drill(backend, args.out)
    except (DrillError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"PASS | orders {report['baseline']['orders']} -> {report['incident']['orders']} -> "
          f"{report['restored']['orders']} | content SHA-256 matched | "
          f"pg_restore: {report['restore_seconds']:.3f}s")
    print(f"Report: {args.out / 'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
