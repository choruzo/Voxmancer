import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { connect, uploadClip } from "./helpers";

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

async function violations(page: Parameters<typeof connect>[0], path: string) {
  await page.goto(path);
  await page.waitForTimeout(400);
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  return results.violations.map((violation) => ({
    id: violation.id,
    nodes: violation.nodes.map((node) => node.target.join(" ")),
  }));
}

test("main views pass a WCAG A/AA scan", async ({ page }) => {
  await connect(page);
  for (const path of ["/", "/new", "/jobs", "/settings"]) {
    expect(await violations(page, path), path).toEqual([]);
  }
});

test("transcript view passes a WCAG A/AA scan", async ({ page }) => {
  await connect(page);
  const jobId = await uploadClip(page);
  await expect(page.getByText("hola mundo").first()).toBeVisible({ timeout: 20_000 });
  expect(await violations(page, `/jobs/${jobId}`)).toEqual([]);
});
