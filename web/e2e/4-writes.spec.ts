import { expect, test } from "@playwright/test";

// Runs last: these change the seeded data. They go through the server actions, so they also
// prove the dashboard sends the API token.
test("dismissing an UNDO flag moves it to Resolved", async ({ page }) => {
  await page.goto("/acme/payments/inbox");
  await page.getByTestId("flag-undo").first().getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByRole("link", { name: /^Undo 2$/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /^Resolved 1$/ })).toBeVisible();
});

test("retiring the stale decision clears the banner and the inbox count", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByRole("link", { name: "Review it" }).click();
  await page.getByRole("button", { name: "Retire", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("retired");
  await expect(page.getByTestId("stale-banner")).toHaveCount(0);
  await expect(page.getByTestId("inbox-count")).toHaveCount(0);
  await expect(page.getByTestId("history")).toContainText("Retired");
});
