import { expect, test } from "@playwright/test";

test("decision: why it was made, what broke, and the three answers", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByTestId("decision-row").filter({ hasText: "urllib3<2" }).click();
  await expect(page).toHaveURL(/\/decisions\/[0-9a-f]+$/);

  await expect(page.getByRole("heading", { level: 1 })).toContainText("urllib3<2");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("approved");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("STALE in PR #2");
  await expect(page.getByTestId("stale-banner")).toContainText("If PR #2 merges");
  await expect(page.getByText("botocore 1.29 breaks on urllib3 2.0")).toBeVisible();

  const broken = page.getByTestId("assumption").filter({ hasText: "botocore is below 1.31" });
  await expect(broken).toContainText("FALSE IN PR #2");
  await expect(broken).toContainText("==1.29.0");
  await expect(broken).toContainText("==1.31.0");
  const proposal = page.getByTestId("assumption").filter({ hasText: "S3 uploads" });
  await expect(proposal).toContainText("PENDING");
  await expect(proposal.getByRole("button", { name: "Approve" })).toBeVisible();

  for (const name of ["Still valid", "Retire"]) {
    await expect(page.getByRole("button", { name })).toBeVisible();
  }
  await expect(page.getByText("Supersede")).toBeVisible();
  // both open flags on this pin are listed, the UNDO from PR #1 too
  await expect(page.getByTestId("open-flags")).toContainText("PR #1");
  await expect(page.getByTestId("open-flags")).toContainText("PR #2");
  await expect(page.getByTestId("history")).toContainText("Flagged STALE by PR #2");
});

test("decision: an unknown id is a 404", async ({ page }) => {
  const res = await page.goto("/acme/payments/decisions/000000000000");
  expect(res?.status()).toBe(404);
});
