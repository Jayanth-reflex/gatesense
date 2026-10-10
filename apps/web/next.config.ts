import type { NextConfig } from "next";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";

const nextConfig: NextConfig = {
  // Standalone output bundles a minimal server (server.js) for the Docker image.
  output: "standalone",
  reactStrictMode: true,
  // Pin the tracing root to this app so the parent-dir lockfile isn't inferred.
  outputFileTracingRoot: dirname(fileURLToPath(import.meta.url)),
};

export default nextConfig;
