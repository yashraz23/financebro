import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // scripts/brand-rename-check.mjs builds into its own folder so its test brand never lands in .next.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  cacheComponents: true,
  async headers() {
    return [
      {
        // The service worker only handles the share sheet; always fetch the latest one.
        source: "/sw.js",
        headers: [
          { key: "Content-Type", value: "application/javascript; charset=utf-8" },
          { key: "Cache-Control", value: "no-cache, no-store, must-revalidate" },
          { key: "Content-Security-Policy", value: "default-src 'self'; script-src 'self'" },
        ],
      },
    ];
  },
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
