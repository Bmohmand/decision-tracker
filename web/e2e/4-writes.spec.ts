import { expect, test } from "@playwright/test";

// Runs last: these change the seeded data. They go through the server actions, so they also
// prove the dashboard sends the API token.
test("dismissing an UNDO flag moves it to Resolved", async ({ page }) => {
  await page.goto("/acme/payments/inbox");
  await page.getByTestId("flag-undo").first().getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByRole("link", { name: /^Undo 2$/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /^Resolved 1$/ })).toBeVisible();
});

test("a STALE from an open PR is answered with still valid, not retire", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByRole("link", { name: "Review it" }).click();
  // retire and supersede would change main before PR #2 merges, so they aren't offered
  await expect(page.getByRole("button", { name: "Retire", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Still valid", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("approved");
  await expect(page.getByTestId("stale-banner")).toHaveCount(0);
  // the two UNDO flags left over from the first test are all that's open now
  await expect(page.getByTestId("inbox-count")).toHaveText("2");
  // only PR #2's flag is answered: the decision on main is not touched (decision 0008)
  await expect(page.getByTestId("history")).toContainText("Reviewed: still valid despite PR #2");
});
