import { expect, test } from "@playwright/test";

test("inbox: flags grouped by PR, STALE with before and after", async ({ page }) => {
  await page.goto("/acme/payments/inbox");
  await expect(page.getByTestId("stale-on-main")).toContainText("Nothing is stale on main");
  await expect(page.getByTestId("pr-group")).toHaveCount(2);
  await expect(page.getByTestId("pr-group").first()).toContainText(
    "PR #2: Upgrade botocore to 1.31.0",
  );

  const stale = page.getByTestId("flag-stale");
  await expect(stale).toHaveCount(1);
  await expect(stale).toContainText("not touched by this PR");
  await expect(stale).toContainText("==1.29.0");
  await expect(stale).toContainText("==1.31.0");
  await expect(page.getByTestId("flag-undo")).toHaveCount(3);

  await page.getByRole("link", { name: /^Stale 1$/ }).click();
  await expect(page.getByTestId("flag-undo")).toHaveCount(0);
  await expect(page.getByTestId("flag-stale")).toHaveCount(1);
});
