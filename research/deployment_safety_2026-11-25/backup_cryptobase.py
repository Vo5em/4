"""Read-only PostgreSQL backup. No app imports, DDL, restore, or service actions.

Credentials stay in memory/child environment, never command arguments or logs.
Uses pg_dump custom format and the SAME exported snapshot as the row manifest.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from datetime import datetime, timezone

import asyncpg
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
NEW_FIELDS = ["historical_level_price", "historical_level_type", "historical_level_status",
              "historical_level_detected_at", "wall_level_distance_bps"]


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def targets():
    url = make_url(os.environ.get("DATABASE_URL") or dotenv_values(ROOT / ".env")["DATABASE_URL"])
    if url.database != "cryptobase":
        raise ValueError("DATABASE_URL must explicitly identify cryptobase")
    base = dict(host=url.host, port=url.port or 5432, user=url.username,
                password=url.password, database=url.database)
    result = {"env": base}
    config = Path(os.environ["APPDATA"]) / "pgAdmin/pgadmin4.db"
    if config.exists():
        with sqlite3.connect(config.as_uri()+"?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            for row in db.execute("SELECT name,host,port,username,maintenance_db,use_ssh_tunnel FROM server"):
                # Reuse only this user's already supplied credentials; never
                # read or decrypt passwords stored by pgAdmin.
                if row["maintenance_db"] != "cryptobase" or row["username"] != url.username or row["use_ssh_tunnel"]:
                    continue
                key = {"CryptoBase": "pgadmin-vps", "test": "pgadmin-tunnel"}.get(row["name"])
                if key:
                    result[key] = {**base, "host": row["host"], "port": row["port"]}
    return result


async def connect(target):
    return await asyncio.wait_for(asyncpg.connect(
        **target, timeout=8, server_settings={
            "default_transaction_read_only": "on", "statement_timeout": "120000",
            "lock_timeout": "5000", "application_name": "cryptobase_readonly_backup_audit",
        }), timeout=10)


async def probe(all_targets):
    results = {}
    for name, target in all_targets.items():
        conn = None
        status = {k: target[k] for k in ("host", "port", "database")}
        try:
            conn = await connect(target)
            async with conn.transaction(readonly=True):
                status["identity"] = dict(await conn.fetchrow(
                    "SELECT current_database() AS database, current_user AS username, "
                    "inet_server_addr()::text AS server_address, inet_server_port() AS server_port, "
                    "current_setting('server_version') AS server_version, "
                    "current_setting('transaction_read_only') AS read_only"
                ))
                status["virtual_trades_count"] = await conn.fetchval("SELECT count(*) FROM public.virtual_trades")
            status["connected"] = True
        except Exception as exc:
            status["connected"] = False
            status["error_type"] = type(exc).__name__
        finally:
            if conn:
                await conn.close(timeout=3)
        results[name] = status
    write_json(OUT / "connection_probe.json", results)
    print(json.dumps(results, indent=2, ensure_ascii=False))


def ident(value):
    return '"' + value.replace('"', '""') + '"'


async def row_manifest(conn):
    tables = await conn.fetch(
        "SELECT n.nspname AS schema, c.relname AS name FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE c.relkind IN ('r','p') AND NOT c.relispartition "
        "AND n.nspname NOT IN ('pg_catalog','information_schema') "
        "AND n.nspname NOT LIKE 'pg_toast%' ORDER BY 1,2"
    )
    result = {}
    for table in tables:
        qualified = ident(table["schema"]) + "." + ident(table["name"])
        # JSONB canonicalises keys. Exclude ONLY the five added columns so
        # this hash can be compared again after the additive migration.
        expression = "to_jsonb(t)"
        if table["schema"] == "public" and table["name"] == "virtual_trades":
            expression += " - ARRAY[" + ",".join("'"+x+"'" for x in NEW_FIELDS) + "]::text[]"
        digest = hashlib.sha256()
        count = 0
        async for row in conn.cursor(f"SELECT ({expression})::text AS data FROM {qualified} t ORDER BY data", prefetch=500):
            data = row["data"].encode("utf-8")
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
            count += 1
        result[qualified] = {"rows": count, "old_columns_sha256": digest.hexdigest()}
    return result


async def backup(source, target):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = ROOT / "backups" / ("cryptobase_" + stamp)
    folder.mkdir(parents=True, exist_ok=False)
    archive = folder / "cryptobase.dump"
    partial = folder / "cryptobase.dump.partial"
    manifest = {"created_at_utc": stamp, "source_name": source,
                "source": {k: target[k] for k in ("host", "port", "database")},
                "status": "started", "test_restore_performed": False}
    conn = None
    try:
        conn = await connect(target)
        async with conn.transaction(readonly=True, isolation="repeatable_read"):
            manifest["identity"] = dict(await conn.fetchrow(
                "SELECT current_database() AS database, current_user AS username, "
                "current_setting('server_version') AS server_version, "
                "current_setting('transaction_read_only') AS read_only, current_timestamp AS snapshot_at"
            ))
            if manifest["identity"]["database"] != "cryptobase" or manifest["identity"]["read_only"] != "on":
                raise ValueError("Wrong database identity or transaction is not read-only")
            snapshot = await conn.fetchval("SELECT pg_export_snapshot()")
            manifest["exported_snapshot"] = snapshot
            manifest["tables"] = await row_manifest(conn)
            manifest["schema_columns"] = [dict(row) for row in await conn.fetch(
                "SELECT table_schema,table_name,column_name,data_type,is_nullable,column_default "
                "FROM information_schema.columns WHERE table_schema NOT IN ('pg_catalog','information_schema') "
                "ORDER BY table_schema,table_name,ordinal_position"
            )]
            env = {**os.environ, "PGHOST": target["host"], "PGPORT": str(target["port"]),
                   "PGUSER": target["user"], "PGPASSWORD": target["password"] or "",
                   "PGDATABASE": "cryptobase", "PGCONNECT_TIMEOUT": "10",
                   "PGOPTIONS": "-c default_transaction_read_only=on -c lock_timeout=5000"}
            args = [str(BIN / "pg_dump.exe"), "--format=custom", "--create", "--verbose",
                    "--no-password", "--snapshot="+snapshot, "--file="+str(partial)]
            with (folder / "pg_dump.log").open("wb") as log:
                done = subprocess.run(args, env=env, stdout=log, stderr=log, timeout=900)
            manifest["pg_dump_exit_code"] = done.returncode
            if done.returncode != 0 or not partial.exists() or partial.stat().st_size == 0:
                raise RuntimeError("pg_dump failed; partial is not a valid backup")
        # Do NOT restore to a database. Parse TOC and decode EVERY archive item
        # to the null device to detect read/decompression errors.
        with (folder / "archive_toc.txt").open("wb") as toc, (folder / "pg_restore_check.log").open("wb") as log:
            listed = subprocess.run([str(BIN / "pg_restore.exe"), "--list", str(partial)], stdout=toc, stderr=log, timeout=120)
            manifest["toc_exit_code"] = listed.returncode
            checked = subprocess.run([str(BIN / "pg_restore.exe"), "--file="+os.devnull,
                                      "--no-owner", "--no-privileges", str(partial)], stdout=log, stderr=log, timeout=900)
            manifest["full_decode_exit_code"] = checked.returncode
        if listed.returncode or checked.returncode:
            raise RuntimeError("Archive validation failed")
        with partial.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        partial.rename(archive)
        manifest.update(status="verified_archive_not_restore_tested", archive=str(archive),
                        size_bytes=archive.stat().st_size, sha256=digest)
        (folder / "SHA256SUMS.txt").write_text(digest+"  cryptobase.dump\n", encoding="ascii")
    except Exception as exc:
        manifest.update(status="failed_not_a_verified_backup", error_type=type(exc).__name__)
    finally:
        if conn:
            await conn.close(timeout=3)
        write_json(folder / "manifest.json", manifest)
    print(json.dumps({k:v for k,v in manifest.items() if k not in ("schema_columns","tables")}, indent=2, default=str))
    return manifest["status"] == "verified_archive_not_restore_tested"


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=("env", "pgadmin-vps", "pgadmin-tunnel"))
    args = parser.parse_args()
    all_targets = targets()
    if not args.source:
        await probe(all_targets)
        return 0
    else:
        return 0 if await backup(args.source, all_targets[args.source]) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
