# Deploy the PWA to Cloudflare Pages

The `apps/web` Next.js app is the user-facing PWA. It fetches everything client-side
from the API, so it can be served as a mostly-static site.

## Build settings

| Setting | Value |
|---|---|
| Framework preset | Next.js |
| Root directory | `apps/web` |
| Build command | `npm run build` |
| Build output | `.next` |

## Environment variables (build-time)

```
NEXT_PUBLIC_API_URL=https://api.gatesense.example.com
NEXT_PUBLIC_GATE_ID=LC-250
NEXT_PUBLIC_VAPID_PUBLIC_KEY=<same public key as the API's VAPID_PUBLIC_KEY>
NEXT_PUBLIC_TELEGRAM_BOT=<bot username, optional>
```

The `NEXT_PUBLIC_*` values are inlined at build time — a rebuild is required to
change them.

## SSR note

This app uses `output: "standalone"` for the Docker image, but the pages themselves
are client components with no server data fetching, so they prerender as static.
On Cloudflare Pages, Next.js App Router runs through
[`@cloudflare/next-on-pages`](https://github.com/cloudflare/next-on-pages); if you
hit adapter friction, two easy alternatives:

- **Vercel** (free tier) — zero-config for Next.js App Router; simplest path.
- **Static export** — since there's no SSR, you can add `output: "export"` in a
  Pages-specific build and deploy the static `out/` directory directly.

CORS is already open on the API (`allow_origins=["*"]`), so the PWA can live on a
different origin than the API.
