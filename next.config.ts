import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  /* W16.5: pin the output-file-tracing root to THIS app. Without the pin,
     Next 16 auto-detects a workspace root by lockfile markers up the tree
     (here: /tmp/my-project, a PolarFS mirror that happens to contain
     package.json + bun.lock), so anchored outputFileTracingExcludes patterns
     such as "mini-services/**" were resolved against the WRONG root and
     mini-services leaked into .next/standalone. The publication guard caught
     it fail-closed (real positive, W16.5). With the pin, anchored excludes
     resolve against the app root and the standalone scope is data-free. */
  outputFileTracingRoot: __dirname,
  /* W16-RUNTIME-RECOVERY (security integration): runtime/recovery data must
     never enter the publication scope (standalone output). Without these
     excludes, Next.js output tracing copies mini-services runtime data
     (data-pilot DB/storage/backups) into .next/standalone — the
     public-publication-guard (fail-closed) then correctly blocks the build.
     Trimming them here keeps the build artifact free of confidential files;
     the guard remains the fail-closed backstop. */
  outputFileTracingExcludes: {
    "*": [
      "mini-services/**",
      "dev/**",
      "db/**",
      "offsite-backups/**",
      "download/**",
      "log-archive/**",
      "upload/**",
      "**/*.bundle",
      "**/*.tar",
      "**/*.tar.gz",
      "**/*.db",
      "**/*.sqlite",
      "**/*.sqlite3",
    ],
  },
  typescript: {
    ignoreBuildErrors: true,
  },
  reactStrictMode: false,
};

export default nextConfig;
