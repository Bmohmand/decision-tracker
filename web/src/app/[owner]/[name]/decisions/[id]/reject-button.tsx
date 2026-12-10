"use client";

import { buttonClass } from "@/components/ui";

// "Not a decision" can't be undone from the dashboard: approving a retired decision is a 409,
// resolve only takes stale ones, and the push sync no longer reopens it (#75). So ask first.
export const REJECT_CONFIRM = "Mark as not a decision? This can't be undone from the dashboard.";

export function RejectButton() {
  return (
    <button
      name="approve"
      value="false"
      className={buttonClass("plain", true)}
      onClick={(e) => {
        if (!window.confirm(REJECT_CONFIRM)) e.preventDefault();
      }}
    >
      Not a decision
    </button>
  );
}
