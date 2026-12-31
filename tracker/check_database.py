"""Run by Vercel before each production build. A failure keeps the running version live."""

import os
import sys

import psycopg
import psycopg.conninfo

if os.environ.get("VERCEL_ENV") == "production":
    url = os.environ.get("POSTGRES_URL", "")
    if not url:
        sys.exit("POSTGRES_URL is not set")
    try:
        with psycopg.connect(url.split("&supa=")[0], connect_timeout=15, prepare_threshold=None) as db:
            print("database works:", db.info.host, db.execute("SELECT 1").fetchone())
    except psycopg.OperationalError as e:
        # What the password looks like, not the password: enough to spot a copying mistake.
        password = psycopg.conninfo.conninfo_to_dict(url.split("&supa=")[0]).get("password", "")
        print("password: 12 or more characters", len(password) >= 12, "| example text", "PASSWORD" in password.upper(),
              "| brackets", any(c in password for c in "[]<>"), "| spaces", any(c.isspace() for c in password),
              "| only letters and numbers", password.isalnum())
        sys.exit(f"database refused: {e}")
    except psycopg.ProgrammingError:  # its text can repeat parts of the address
        sys.exit("POSTGRES_URL is not a valid address")
