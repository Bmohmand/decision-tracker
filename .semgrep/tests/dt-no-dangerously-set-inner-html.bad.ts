// Positive cases for dt-no-dangerously-set-inner-html in a plain .ts file (no JSX).
import { createElement } from "react";

export function legacy(html: string) {
  // ruleid: dt-no-dangerously-set-inner-html
  return createElement("div", { dangerouslySetInnerHTML: { __html: html } });
}
