import { expect, test } from "@playwright/test";

import { READ_ONLY } from "../playwright.config";

// Before the writes in 4-: with no sign-in and no shared login the dashboard can't take a
// change, so it shows no control that could only answer "read-only", and says where answers go.
test.use({ baseURL: READ_ONLY });

test("the inbox shows no Resolve or Dismiss", async ({ page }) => {
  await page.goto("/acme/payments/inbox");
  await expect(page.getByTestId("flag-undo").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Dismiss", exact: true })).toHaveCount(0);
  // exact: the "Resolved" tab is a link too
  await expect(page.getByRole("link", { name: "Resolve", exact: true })).toHaveCount(0);
});

test("a decision page points to the PR comment instead of buttons", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByRole("link", { name: "Review it" }).click();
  const banner = page.getByTestId("stale-banner");
  await expect(banner).toContainText(/Answer on PR #2: \/still-valid [0-9a-f]{12}/);
  await expect(page.getByRole("button", { name: "Still valid", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Approve decision" })).toHaveCount(0);
  await expect(page.getByTestId("assume-form")).toHaveCount(0);
});

test("missing reasons has no Save form", async ({ page }) => {
  await page.goto("/acme/payments/reasons");
  await expect(page.getByTestId("missing-reason").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Save", exact: true })).toHaveCount(0);
  await expect(page.getByText("Ask whoever", { exact: false })).toBeVisible();
});
