"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense } from "react";

// SPEC §8: bottom bar on phones, side bar on desktop.
const ITEMS = [
  { href: "/", label: "Runway" },
  { href: "/inbox", label: "Inbox" },
  { href: "/splits", label: "Splits" },
  { href: "/coach", label: "Coach" },
  { href: "/more", label: "More" },
];

// The current path is request data on dynamic routes (like a group page), so it is read inside
// Suspense; until then the bar shows with nothing highlighted.
export function Nav({ appName }: { appName: string }) {
  return (
    <Suspense fallback={<NavBar appName={appName} path={null} />}>
      <NavWithPath appName={appName} />
    </Suspense>
  );
}

function NavWithPath({ appName }: { appName: string }) {
  return <NavBar appName={appName} path={usePathname()} />;
}

function NavBar({ appName, path }: { appName: string; path: string | null }) {
  const active = (href: string) => path !== null && (href === "/" ? path === "/" : path.startsWith(href));
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-20 border-t border-white/10 bg-asphalt text-[#F7F9F8] md:static md:inset-auto md:w-52 md:shrink-0 md:border-t-0 md:border-r md:pt-6"
    >
      <p className="hidden px-5 pb-6 text-lg font-bold md:block">{appName}</p>
      <ul className="flex md:flex-col">
        {ITEMS.map((item) => (
          <li key={item.href} className="flex-1 md:flex-none">
            <Link
              href={item.href}
              aria-current={active(item.href) ? "page" : undefined}
              className={`flex min-h-14 items-center justify-center px-2 text-sm font-bold tracking-wide uppercase md:justify-start md:px-5 md:text-base ${
                active(item.href) ? "text-sign-yellow" : "text-[#F7F9F8]/80 hover:text-[#F7F9F8]"
              }`}
            >
              {item.label}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}
