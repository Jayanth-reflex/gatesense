# Postgres on Supabase (free tier)

Supabase gives a managed Postgres (500 MB free) that drops straight into
`DATABASE_URL`.

## Setup

1. Create a project; note the database password.
2. Get the connection string from **Project Settings → Database → Connection string
   → URI**, and convert it to the asyncpg driver GateSense uses:

   ```
   DATABASE_URL=postgresql+asyncpg://postgres:<password>@db.<ref>.supabase.co:5432/postgres
   ```

3. Run migrations against it once:

   ```bash
   cd apps/api
   DATABASE_URL="postgresql+asyncpg://..." uv run alembic upgrade head
   DATABASE_URL="postgresql+asyncpg://..." uv run python -m gatesense.ingest.seed --source samples
   ```

## Connection pooling / pgbouncer

Supabase offers a pooled endpoint (port `6543`, transaction mode). **asyncpg does
not work with pgbouncer transaction mode** because it relies on prepared
statements and session state. Use one of:

- The **direct** connection (port `5432`, "Session" — shown above). Fine for a
  single always-on API process.
- The pooler in **session** mode, if you need it.

If you must use transaction-mode pooling, disable statement caching:
`create_async_engine(url, connect_args={"statement_cache_size": 0})` — but the
direct connection is simplest for this workload.

## Extensions

The initial migration enables `btree_gist` (for the `subscriptions.quiet_hours`
range column). Supabase allows this via `CREATE EXTENSION`; the migration handles
it, but if permissions block it, enable `btree_gist` from **Database → Extensions**
first.
