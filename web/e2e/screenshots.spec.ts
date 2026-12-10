import { expect, test } from "@playwright/test";

import { connect, uploadClip } from "./helpers";

const dir = "../docs/screenshots";

test.skip(
  process.env.VOXMANCER_SCREENSHOTS !== "1",
  "set VOXMANCER_SCREENSHOTS=1 to refresh the documentation screenshots",
);

test("capture the main views", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await connect(page);

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Panel" })).toBeVisible();
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${dir}/01-dashboard.png`, fullPage: true });

  await page.goto("/new");
  await expect(page.getByRole("heading", { name: "Nueva transcripción" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Iniciar transcripción" })).toBeVisible();
  await page.screenshot({ path: `${dir}/02-new-transcription.png`, fullPage: true });

  const jobId = await uploadClip(page);
  await expect(page.getByText("hola mundo").first()).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Cargar audio" }).click();
  await expect(page.locator("audio")).toBeVisible({ timeout: 10_000 });
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${dir}/03-transcript.png`, fullPage: true });

  await page.goto("/jobs");
  await expect(page.getByRole("heading", { name: "Trabajos" })).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${dir}/04-jobs.png`, fullPage: true });

  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Ajustes" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Claves API" })).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${dir}/05-settings.png`, fullPage: true });

  expect(jobId).not.toBe("");
});
