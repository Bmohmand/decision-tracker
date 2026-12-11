import type { ReactNode } from "react";

const TONES = {
  ok: "bg-okbg text-ok",
  undo: "bg-undobg text-undo",
  unk: "bg-unkbg text-unk",
  // the only solid, red badge on any page
  stale: "bg-stale text-white",
} as const;

export function Badge({ tone, children }: { tone: keyof typeof TONES; children: ReactNode }) {
  return (
    <span
      className={`inline-block rounded px-1.5 py-px text-[12.5px] font-semibold whitespace-nowrap ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

export function Card({ className = "", children }: { className?: string; children: ReactNode }) {
  return (
    <div className={`rounded-xl border border-line bg-card px-5 py-4 ${className}`}>
      {children}
    </div>
  );
}

export function SectionTitle({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="mt-10 mb-3 flex items-baseline gap-3">
      <h2 className="text-[19px] font-semibold text-ink">{children}</h2>
      {aside && <span className="text-muted">{aside}</span>}
    </div>
  );
}

/** Page heading with one plain line under it. */
export function PageTitle({ children, lead }: { children: ReactNode; lead?: ReactNode }) {
  return (
    <div className="mb-6">
      <h1 className="text-[28px] leading-tight font-semibold">{children}</h1>
      {lead && <p className="mt-1.5 max-w-[760px] text-muted">{lead}</p>}
    </div>
  );
}

const BUTTONS = {
  plain: "border-line2 bg-raised text-ink hover:no-underline",
  primary: "border-ink bg-ink text-bg hover:no-underline",
  danger: "border-stale bg-stale text-white",
} as const;

export const buttonClass = (kind: keyof typeof BUTTONS = "plain", small = false) =>
  `inline-block cursor-pointer rounded-md border font-medium ${BUTTONS[kind]} ${
    small ? "px-2.5 py-0.5 text-[13.5px]" : "px-3.5 py-1.5"
  }`;

/** Check details use backticks around values ("changed from `<2` to `==2.2.3`"). */
export function Ticks({ text }: { text: string }) {
  return (
    <>
      {text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}
    </>
  );
}

export function StaleBanner({ title, children, actions }: {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div
      data-testid="stale-banner"
      className="mb-4 flex items-center gap-4 rounded-lg border border-l-[5px] border-staleline border-l-stale bg-stalebg px-4 py-3.5"
    >
      <div className="flex-1">
        <div className="text-[16.5px] font-semibold text-stale">{title}</div>
        {children}
      </div>
      {actions}
    </div>
  );
}

export function ErrorNote({ message }: { message?: string }) {
  if (!message) return null;
  return (
    <p role="alert" data-testid="error-note" className="mb-4 rounded-md border border-line bg-undobg px-3 py-2 text-undo">
      {message}
    </p>
  );
}
