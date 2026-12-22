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
    icons: [{ src: "/favicon.ico", sizes: "any", type: "image/x-icon" }],
  };
}
