"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

/** A header link that shows which page you are on. */
export function NavLink({ href, label, count, testId, exact = false, quiet = false }: {
  href: string;
  label: string;
  count?: number;
  testId?: string;
  exact?: boolean;
  /** a count that is a to-do, not an alarm: red stays for things that need an answer */
  quiet?: boolean;
}) {
  const path = usePathname();
  const here = exact ? path === href : path === href || path.startsWith(href + "/");
  return (
    <Link
      href={href}
      aria-current={here ? "page" : undefined}
      className={`relative flex items-center gap-1.5 py-4 text-[15px] ${
        here ? "text-bandink" : "text-bandmuted hover:text-bandink"
      }`}
    >
      {label}
      {count !== undefined && count > 0 && (
        <span
          data-testid={testId}
          className={`rounded-full px-1.5 text-[12px] leading-[18px] font-bold ${
            quiet ? "bg-[#33453d] text-bandink" : "bg-stale text-white"
          }`}
        >
          {count}
        </span>
      )}
      {here && <span className="absolute inset-x-0 bottom-0 h-[3px] rounded-t bg-bandink" />}
    </Link>
  );
}
