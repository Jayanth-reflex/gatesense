import type { NextConfig } from "next";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";

const nextConfig: NextConfig = {
  // Standalone output bundles a minimal server (server.js) for the Docker image.
  // Vercel builds its own output format and sets VERCEL=1, so skip it there.
  output: process.env.VERCEL ? undefined : "standalone",
  reactStrictMode: true,
  // Pin the tracing root to this app so the parent-dir lockfile isn't inferred.
  outputFileTracingRoot: dirname(fileURLToPath(import.meta.url)),
};

export default nextConfig;
