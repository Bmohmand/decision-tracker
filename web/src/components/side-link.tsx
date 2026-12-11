"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

/** A sidebar row that shows which page you are on. */
export function SideLink({ href, children, count, alert = false, exact = false, testId }: {
  href: string;
  children: ReactNode;
  count?: number;
  /** red count: things that need an answer. Otherwise a quiet grey count. */
  alert?: boolean;
  exact?: boolean;
  testId?: string;
}) {
  const path = usePathname();
  const here = exact ? path === href : path === href || path.startsWith(href + "/");
  return (
    <Link
      href={href}
      aria-current={here ? "page" : undefined}
      className={`flex items-center gap-2 rounded-md px-2.5 py-[7px] text-[14px] hover:no-underline ${
        here ? "bg-[#1c1e22] text-ink" : "text-muted hover:bg-[#15171a] hover:text-ink"
      }`}
    >
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {count !== undefined && count > 0 && (
        <span
          data-testid={testId}
          className={`rounded-full px-1.5 text-[12px] leading-[18px] font-semibold tabular-nums ${
            alert ? "bg-stale text-white" : "bg-[#24272c] text-muted"
          }`}
        >
          {count}
        </span>
      )}
    </Link>
  );
}
