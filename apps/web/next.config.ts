import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // scripts/brand-rename-check.mjs builds into its own folder so its test brand never lands in .next.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  cacheComponents: true,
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
