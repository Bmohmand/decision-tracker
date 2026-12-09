import type { ReactNode } from "react";

const TONES = {
  ok: "bg-okbg text-ok",
  undo: "bg-undobg text-undo",
  unk: "bg-unkbg text-unk",
  // the only solid, red badge on any page
  stale: "bg-stale text-white tracking-wide",
} as const;

export function Badge({ tone, children }: { tone: keyof typeof TONES; children: ReactNode }) {
  return (
    <span
      className={`inline-block rounded-full px-2 py-px text-xs font-semibold whitespace-nowrap ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

export function Card({ className = "", children }: { className?: string; children: ReactNode }) {
  return (
    <div className={`rounded-lg border border-line bg-card px-4 py-3.5 ${className}`}>
      {children}
    </div>
  );
}

export function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <h2 className="mt-6 mb-2 text-[13px] font-semibold tracking-wide text-muted uppercase">
      {children}
    </h2>
  );
}

const BUTTONS = {
  plain: "border-line bg-card text-ink",
  primary: "border-accent bg-accent text-white",
  danger: "border-stale bg-stale text-white",
} as const;

export const buttonClass = (kind: keyof typeof BUTTONS = "plain", small = false) =>
  `inline-block cursor-pointer rounded-md border font-medium ${BUTTONS[kind]} ${
    small ? "px-2.5 py-0.5 text-[12.5px]" : "px-3.5 py-1.5"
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
        <div className="text-[15px] font-semibold text-stale">{title}</div>
        {children}
      </div>
      {actions}
    </div>
  );
}

export function ErrorNote({ message }: { message?: string }) {
  if (!message) return null;
  return (
    <p role="alert" className="mb-4 rounded-md border border-line bg-undobg px-3 py-2 text-undo">
      {message}
    </p>
  );
}
