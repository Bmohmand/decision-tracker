import { expect, test } from "@playwright/test";

import { safeBack } from "../src/lib/paths";

// where a form or sign-in sends someone afterwards: only pages of this site (#128 review)
test("back links stay on this site", () => {
  expect(safeBack("/acme/payments/inbox")).toBe("/acme/payments/inbox");
  expect(safeBack("/acme/payments?q=x#top")).toBe("/acme/payments?q=x");
  for (const bad of ["//evil.example", "/\\evil.example", "https://evil.example", "/\t/evil.example", "/\n/evil.example", "/\r/evil.example", "", undefined, 3]) {
    expect(safeBack(bad)).toBe("/");
  }
});
