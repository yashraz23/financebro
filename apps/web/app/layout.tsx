import type { Metadata, Viewport } from "next";
import { B612, B612_Mono } from "next/font/google";
import { brand } from "@/lib/brand";
import "./globals.css";

// B612 was designed for cockpit screens, so figures stay easy to tell apart (SPEC §8).
const b612 = B612({ variable: "--font-b612", subsets: ["latin"], weight: ["400", "700"] });
const b612Mono = B612_Mono({ variable: "--font-b612-mono", subsets: ["latin"], weight: ["400", "700"] });

export const metadata: Metadata = {
  title: { default: brand.name, template: `%s · ${brand.name}` },
  description: brand.tagline,
  applicationName: brand.name,
};

export const viewport: Viewport = {
  themeColor: "#1E2326",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${b612.variable} ${b612Mono.variable} h-full antialiased`}>
      <body className="min-h-full flex flex-col">{children}</body>
    </html>
  );
}
