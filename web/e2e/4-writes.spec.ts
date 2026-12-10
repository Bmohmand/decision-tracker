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

test("a missing reason can be written from the dashboard", async ({ page }) => {
  await page.goto("/acme/payments/reasons");
  const item = page.getByTestId("missing-reason").filter({ hasText: "fastapi==0.115.0" });
  await item.getByRole("textbox").fill("0.116 changed the lifespan API we rely on");
  await item.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("missing-reason")).toHaveCount(1);
  await page.goto("/acme/payments?q=fastapi");
  const row = page.getByTestId("decision-row").filter({ hasText: "fastapi==0.115.0" });
  await expect(row).toContainText("0.116 changed the lifespan API we rely on");
  await row.click();
  await expect(page.getByText("From note by e2e")).toBeVisible();
  await expect(page.getByTestId("history")).toContainText("Reason written");
});

test("an assumption with a check is added, approved, and waits for main", async ({ page }) => {
  await page.goto("/acme/payments?q=fastapi");
  await page.getByTestId("decision-row").filter({ hasText: "fastapi==0.115.0" }).click();
  const form = page.getByTestId("assume-form");
  await form.getByText("Add an assumption").click();
  await form.getByLabel("What has to stay true").fill("starlette is below 0.42");
  await form.getByLabel(/Check/).fill("dependency:nonsense!!");
  await form.getByRole("button", { name: "Add assumption" }).click();
  await expect(page.getByTestId("error-note")).toContainText("bad check");

  await form.getByText("Add an assumption").click();
  await form.getByLabel("What has to stay true").fill("fastapi stays on 0.115");
  await form.getByLabel(/Check/).fill("dependency:fastapi==0.115.0");
  await form.getByRole("button", { name: "Add assumption" }).click();
  const added = page.getByTestId("assumption").filter({ hasText: "fastapi stays on 0.115" });
  await expect(added).toContainText("PENDING");
  await expect(added).toContainText("Approved by e2e");
});
