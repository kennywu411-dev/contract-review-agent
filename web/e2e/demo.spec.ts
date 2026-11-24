import { expect, test } from "@playwright/test";

// 演示流程：挑示例合同 → 多 Agent 审查过程 → 金额汇总 → 逐条采纳 → 导出 Word；反问补全立场；评测页。

test("金额测算：多 Agent 审查、金额汇总、采纳后导出 Word", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("回放", { exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: /4 行标的采购合同/ }).click();
  await expect(page.getByText(/5 个 Agent 并行/)).toBeVisible();
  await expect(page.getByText("金额测算 Agent", { exact: false })).toBeVisible();
  await expect(page.getByText("¥384,706.94").first()).toBeVisible();
  const adopt = page.getByRole("button", { name: "采纳", exact: true });
  await adopt.nth(0).click();
  await adopt.nth(1).click();
  const exportBtn = page.getByRole("button", { name: /导出 Word（2 条）/ });
  await expect(exportBtn).toBeEnabled();
  const [resp] = await Promise.all([page.waitForResponse((r) => r.url().includes("/api/report.docx")), exportBtn.click()]);
  expect(resp.status()).toBe(200);
  expect(resp.headers()["content-type"]).toContain("wordprocessingml");
});

test("改写建议：改写后的内容进报告", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /4 行标的采购合同/ }).click();
  await expect(page.getByText("¥384,706.94").first()).toBeVisible();
  await page.getByRole("button", { name: "改写建议" }).first().click();
  const box = page.getByRole("textbox", { name: "改写后的修改建议" });
  await box.fill("e2e：改成定金不超过合同总额 20%");
  const [resp] = await Promise.all([
    page.waitForResponse((r) => r.url().includes("/api/report.docx")),
    page.getByRole("button", { name: /导出 Word（1 条）/ }).click(),
  ]);
  const body = resp.request().postDataJSON() as { findings: { decision: string; edited_suggestion?: string }[] };
  expect(body.findings[0]).toMatchObject({ decision: "edit", edited_suggestion: "e2e：改成定金不超过合同总额 20%" });
});

test("反问：甲乙方留空时先问立场，补全后给出意见", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /甲乙方留空/ }).click();
  // 回放只录了甲方这一种回答：乙方按钮不可点，免得用甲方的录制回答乙方的问题
  await expect(page.getByRole("button", { name: "我方是乙方" })).toBeDisabled();
  await page.getByRole("button", { name: "我方是甲方" }).click();
  await expect(page.getByText(/5 条意见/)).toBeVisible();
});

test("评测页：核心数字在首屏，逐次运行折叠", async ({ page }) => {
  await page.goto("/eval/");
  await expect(page.getByText("132–133 / 133")).toBeVisible();
  await expect(page.getByText("6.6% → 0.8%")).toBeVisible();
  await expect(page.getByText("75 / 75")).toBeVisible();
  await expect(page.getByRole("button", { name: /逐次运行/ })).toBeVisible();
});
