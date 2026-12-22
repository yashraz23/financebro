// The app name and tagline come only from the repo-root brand.json (SPEC §5).
// Never type the name anywhere in apps/: scripts/check-brand.mjs fails the build if you do.
import raw from "../../../brand.json";

export type Brand = {
  name: string;
  shortName: string;
  tagline: string;
  supportEmail: string;
};

export const brand: Brand = {
  name: raw.name,
  shortName: raw.short_name,
  tagline: raw.tagline,
  supportEmail: raw.support_email,
};
