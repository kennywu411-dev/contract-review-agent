import { expect, test } from "@playwright/test";

test("手机：没有横向滚动，导航收成抽屉", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /签之前/ })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "展开或收起侧栏" }).click();
  await page.getByRole("link", { name: "评测" }).click();
  await expect(page.getByText("75 / 75")).toBeVisible();
});
