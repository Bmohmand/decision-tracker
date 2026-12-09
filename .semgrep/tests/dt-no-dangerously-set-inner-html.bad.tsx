// Positive cases for dt-no-dangerously-set-inner-html.
import { createElement } from "react";

export function Reason({ html }: { html: string }) {
  // ruleid: dt-no-dangerously-set-inner-html
  return <div className="reason" dangerouslySetInnerHTML={{ __html: html }} />;
}

export function Snippet({ html }: { html: string }) {
  // ruleid: dt-no-dangerously-set-inner-html
  return <pre dangerouslySetInnerHTML={{ __html: html }}></pre>;
}

export function Legacy(html: string) {
  // ruleid: dt-no-dangerously-set-inner-html
  return createElement("div", { dangerouslySetInnerHTML: { __html: html } });
}
