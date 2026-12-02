"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const links = [
  { href: "/", label: "Overview" },
  { href: "/incidents", label: "Recordings" },
  { href: "/investigate", label: "Live investigation" },
  { href: "/benchmarks", label: "Benchmarks" },
  { href: "/engineering", label: "Engineering" },
];

export function Navigation() {
  const pathname = usePathname();
  return (
    <header className="site-header">
      <nav className="site-navigation" aria-label="Main navigation">
        {links.map(({ href, label }) => {
          const active = pathname === href || (href !== "/" && pathname.startsWith(href + "/"));
          return (
            <Link key={href} href={href} aria-current={active ? "page" : undefined}>
              {label}
            </Link>
          );
        })}
      </nav>
    </header>
  );
}
