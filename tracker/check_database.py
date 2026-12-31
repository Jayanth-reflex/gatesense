"""Run by Vercel before each production build. A failure keeps the running version live."""

import os
import sys

import psycopg

if os.environ.get("VERCEL_ENV") == "production":
    url = os.environ.get("POSTGRES_URL", "")
    if not url:
        sys.exit("POSTGRES_URL is not set")
    try:
        with psycopg.connect(url.split("&supa=")[0], connect_timeout=15, prepare_threshold=None) as db:
            print("database works:", db.info.host, db.execute("SELECT 1").fetchone())
    except psycopg.OperationalError as e:
        sys.exit(f"database refused: {e}")
    except psycopg.ProgrammingError:  # its text can repeat parts of the address
        sys.exit("POSTGRES_URL is not a valid address")
