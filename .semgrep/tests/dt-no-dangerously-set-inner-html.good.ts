// Negative cases for dt-no-dangerously-set-inner-html in a plain .ts file: text stays text.
import { createElement } from "react";

export function plain(text: string) {
  // ok: dt-no-dangerously-set-inner-html
  return createElement("div", { className: "reason" }, text);
}
