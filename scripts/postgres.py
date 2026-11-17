"""Manage a project-owned PostgreSQL cluster on Windows, without a service.

Only install contacts the official EDB download host. Other commands operate
locally. Credentials and binaries are kept in Git-ignored project files.
"""

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import urllib.request
import zipfile
from datetime import datetime

import psycopg
from psycopg import sql
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".local"
BIN = LOCAL / "pgsql" / "bin"
PGDATA = LOCAL / "pgdata"
ADMIN_ENV = LOCAL / "postgres-admin.env"
APP_ENV = ROOT / ".env"
VERSION = "17.12"
DOWNLOAD_URL = f"https://get.enterprisedb.com/postgresql/postgresql-{VERSION}-1-windows-x64-binaries.zip"


def private_local_path(path, *, directory=False):
    """Keep generated credentials and database files private to this Windows account."""
    if os.name != "nt":
        path.chmod(0o700 if directory else 0o600)
        return
    account = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    access = "(OI)(CI)(F)" if directory else "(F)"
    subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r",
         f"{account}:{access}", f"*S-1-5-18:{access}", f"*S-1-5-32-544:{access}"],
        check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )


def run_pg(program, *args, env=None):
    # A Windows server can inherit pg_ctl's pipes and keep them open after
    # pg_ctl exits. Send startup output to NUL; PostgreSQL itself logs via -l.
    background_start = program == "pg_ctl" and "start" in args
    result = subprocess.run(
        [str(BIN / f"{program}.exe"), *map(str, args)],
        stdout=subprocess.DEVNULL if background_start else subprocess.PIPE,
        stderr=subprocess.DEVNULL if background_start else subprocess.PIPE,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.stdout:
        print(result.stdout.decode("utf-8", errors="replace"), end="")
    if result.stderr:
        print(result.stderr.decode("utf-8", errors="replace"), end="", file=sys.stderr)
    result.check_returncode()
    return result


def install():
    if os.name != "nt":
        raise RuntimeError("This bundled installer is Windows-only; use a local PostgreSQL on other systems.")
    LOCAL.mkdir(exist_ok=True)
    private_local_path(LOCAL, directory=True)
    if (BIN / "pg_ctl.exe").exists() and (LOCAL / "postgresql-download.json").exists():
        run_pg("postgres", "--version")
        return
    archive = LOCAL / f"postgresql-{VERSION}.zip"
    if not archive.exists():
        print(f"Downloading PostgreSQL {VERSION} from EDB...", flush=True)
        partial = archive.with_suffix(".partial")
        with urllib.request.urlopen(DOWNLOAD_URL, timeout=60) as response, partial.open("wb") as target:
            copied = 0
            last_report = 0
            while chunk := response.read(1024 * 1024):
                target.write(chunk)
                copied += len(chunk)
                if copied - last_report >= 32 * 1024 * 1024:
                    print(f"Downloaded {copied // (1024 * 1024)} MiB", flush=True)
                    last_report = copied
        partial.replace(archive)
    print("Extracting server, client tools and libraries...", flush=True)
    with zipfile.ZipFile(archive) as package:
        for member in package.infolist():
            if not member.filename.startswith(("pgsql/bin/", "pgsql/lib/", "pgsql/share/")):
                continue
            target = (LOCAL / member.filename).resolve()
            if LOCAL.resolve() not in target.parents:
                raise RuntimeError("Unsafe path in PostgreSQL archive.")
            package.extract(member, LOCAL)
    run_pg("postgres", "--version")
    (LOCAL / "postgresql-download.json").write_text(
        json.dumps({"version": VERSION, "source": DOWNLOAD_URL}, indent=2), encoding="utf-8"
    )


def app_config():
    if not APP_ENV.exists():
        raise RuntimeError("No .env; run the init command first.")
    config = dotenv_values(APP_ENV)
    if config.get("POSTGRES_HOST") != "127.0.0.1":
        raise RuntimeError("The bundled cluster requires POSTGRES_HOST=127.0.0.1.")
    for key in ["POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_PORT"]:
        if not config.get(key) or config[key].startswith("replace-with-"):
            raise RuntimeError(f"Set {key} in .env, or use init on a fresh checkout.")
    return config


def connection_config(config, *, admin=False):
    credentials = dotenv_values(ADMIN_ENV) if admin else config
    return {
        "host": "127.0.0.1",
        "port": int(config["POSTGRES_PORT"]),
        "dbname": "postgres" if admin else config["POSTGRES_DB"],
        "user": "scholar_trace_admin" if admin else config["POSTGRES_USER"],
        "password": credentials["POSTGRES_ADMIN_PASSWORD"] if admin else config["POSTGRES_PASSWORD"],
        "connect_timeout": 5,
    }


def is_running():
    if not (PGDATA / "PG_VERSION").exists():
        return False
    result = subprocess.run(
        [str(BIN / "pg_ctl.exe"), "-D", str(PGDATA), "status"],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode not in (0, 3):
        raise RuntimeError("Cannot determine local PostgreSQL status.")
    return result.returncode == 0


def start():
    config = app_config()
    if not (PGDATA / "PG_VERSION").exists():
        raise RuntimeError("No local database cluster; run init first.")
    if not is_running():
        run_pg("pg_ctl", "-D", PGDATA, "-l", LOCAL / "postgres.log", "-w", "start")
    with psycopg.connect(**connection_config(config, admin=True)) as connection:
        actual_path = connection.execute("SHOW data_directory").fetchone()[0]
        if Path(actual_path).resolve() != PGDATA.resolve():
            raise RuntimeError("The configured port belongs to another database cluster.")
    print(f"PostgreSQL ready at 127.0.0.1:{config['POSTGRES_PORT']}", flush=True)


def initialize(port=None):
    if port is not None and not 1024 <= port <= 65535:
        raise RuntimeError("The local PostgreSQL port must be between 1024 and 65535.")
    if APP_ENV.exists() and port is not None:
        existing = app_config()
        if int(existing["POSTGRES_PORT"]) != port:
            raise RuntimeError("The requested port differs from .env. Existing settings were not changed.")
    if (PGDATA / "PG_VERSION").exists() and not APP_ENV.exists():
        raise RuntimeError("Existing database has no .env. Restore the original credentials; no new password was generated.")
    install()
    if not APP_ENV.exists():
        APP_ENV.write_text(
            f"DJANGO_SECRET_KEY={secrets.token_urlsafe(48)}\n"
            f"DJANGO_DEBUG=true\nPOSTGRES_HOST=127.0.0.1\nPOSTGRES_PORT={port or 55432}\n"
            "POSTGRES_DB=scholar_trace\nPOSTGRES_USER=scholar_trace\n"
            f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n", encoding="utf-8"
        )
    private_local_path(APP_ENV)
    config = app_config()
    if not ADMIN_ENV.exists():
        if (PGDATA / "PG_VERSION").exists():
            raise RuntimeError("Existing cluster has no admin credential file; refusing to replace it.")
        ADMIN_ENV.write_text(f"POSTGRES_ADMIN_PASSWORD={secrets.token_urlsafe(32)}\n", encoding="utf-8")
    if not (PGDATA / "PG_VERSION").exists():
        if PGDATA.exists() and any(PGDATA.iterdir()):
            raise RuntimeError("The data directory is nonempty; no existing files will be overwritten.")
        password_file = LOCAL / "initdb-password.tmp"
        password_file.write_text(dotenv_values(ADMIN_ENV)["POSTGRES_ADMIN_PASSWORD"], encoding="utf-8")
        try:
            run_pg("initdb", "-D", PGDATA, "-U", "scholar_trace_admin", "--pwfile", password_file,
                   "--encoding=UTF8", "--locale=C", "--auth=scram-sha-256", "--data-checksums")
        finally:
            password_file.unlink(missing_ok=True)
        with (PGDATA / "postgresql.conf").open("a", encoding="utf-8") as config_file:
            config_file.write(
                "\n# ScholarTrace project-owned local development database\n"
                "listen_addresses = '127.0.0.1'\n"
                f"port = {int(config['POSTGRES_PORT'])}\n"
                "password_encryption = 'scram-sha-256'\n"
                "timezone = 'UTC'\n"
            )
    start()
    with psycopg.connect(**connection_config(config, admin=True), autocommit=True) as connection:
        role_name = config["POSTGRES_USER"]
        if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role_name]).fetchone():
            # CREATEDB is for Django's isolated test database; the app is not a superuser.
            connection.execute(sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEROLE CREATEDB NOREPLICATION"
            ).format(sql.Identifier(role_name), sql.Literal(config["POSTGRES_PASSWORD"])))
        owner = connection.execute(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", [config["POSTGRES_DB"]]
        ).fetchone()
        if not owner:
            connection.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(
                sql.Identifier(config["POSTGRES_DB"]), sql.Identifier(role_name)
            ))
        elif owner[0] != role_name:
            raise RuntimeError("Existing database has a different owner; no changes were made to its ownership.")
    with psycopg.connect(**connection_config(config)) as connection:
        connection.execute("SELECT 1")
    print(f"Database {config['POSTGRES_DB']} initialized; credentials saved locally, not printed.")


def backup():
    config = app_config()
    target_dir = ROOT / "data" / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    private_local_path(ROOT / "data", directory=True)
    target = target_dir / f"scholar-trace-{datetime.now():%Y%m%d-%H%M%S-%f}.dump"
    environment = os.environ.copy()
    environment["PGPASSWORD"] = config["POSTGRES_PASSWORD"]
    run_pg("pg_dump", "--host=127.0.0.1", f"--port={config['POSTGRES_PORT']}",
           f"--username={config['POSTGRES_USER']}", "--no-password", "--format=custom", "--no-owner",
           "--file", target, config["POSTGRES_DB"], env=environment)
    print(f"Backup saved: {target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "init", "start", "stop", "status", "backup"])
    parser.add_argument("--port", type=int, help="Port for a new cluster (init only; default 55432).")
    arguments = parser.parse_args()
    command = arguments.command
    if arguments.port is not None and command != "init":
        parser.error("--port is only supported by init")
    if command == "install":
        install()
    elif command == "init":
        initialize(port=arguments.port)
    elif command == "start":
        start()
    elif command == "stop":
        if is_running():
            run_pg("pg_ctl", "-D", PGDATA, "-m", "fast", "-w", "stop")
        else:
            print("PostgreSQL is already stopped.")
    elif command == "status":
        print("PostgreSQL is running." if is_running() else "PostgreSQL is stopped.")
    elif command == "backup":
        backup()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(f"Database setup failed: {error}", file=sys.stderr)
        sys.exit(1)
    except psycopg.Error:
        # Do not include SQL parameters or connection credentials in output.
        print("Database connection/setup failed. Check the local .env and PostgreSQL log.", file=sys.stderr)
        sys.exit(1)
