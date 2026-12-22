import type { MetadataRoute } from "next";
import { brand } from "@/lib/brand";

// The install name comes from brand.json, so renaming the app never needs a code change (SPEC §5).
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: brand.name,
    short_name: brand.shortName,
    description: brand.tagline,
    start_url: "/",
    display: "standalone",
    background_color: "#1E2326",
    theme_color: "#1E2326",
    icons: [
      { src: "/favicon.ico", sizes: "any", type: "image/x-icon" },
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
    // Android's share sheet sends screenshots here once the app is installed (SPEC §7.1). The
    // service worker (public/sw.js) catches the POST; iPhone users upload or paste instead.
    share_target: {
      action: "/share-target",
      method: "post",
      enctype: "multipart/form-data",
      params: {
        files: [{ name: "image", accept: ["image/png", ".png", "image/jpeg", ".jpg", ".jpeg", "image/webp", ".webp"] }],
      },
    },
  };
}
