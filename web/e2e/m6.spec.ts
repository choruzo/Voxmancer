import { expect, test } from "@playwright/test";

import { connect, uploadClip } from "./helpers";

test("searches the persisted history and shows the matched field", async ({ page }) => {
  await connect(page);
  const jobId = await uploadClip(page);
  await expect(page.getByText("hola mundo").first()).toBeVisible({ timeout: 30_000 });

  await page.getByRole("link", { name: "Buscar", exact: true }).click();
  await page.getByLabel(/Buscar en las transcripciones/).fill("hola");
  await page.getByRole("button", { name: "Buscar" }).click();
  await expect(page.getByText("hola mundo").first()).toBeVisible();
  await expect(page.getByText(jobId.slice(0, 8)).first()).toBeVisible();
});

test("runs diarization and exports with a selected template", async ({ page }) => {
  await connect(page);
  await uploadClip(page);
  await expect(page.getByText("hola mundo").first()).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "Diarizar" }).click();
  await expect(page.getByText(/hablante\(s\) detectado\(s\)/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/Resultado sintético de pruebas/)).toBeVisible();

  await page.getByLabel("Plantilla de exportación").selectOption("diarized_report");
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "HTML", exact: true }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.html$/);
});

test("live persistence is opt-in and visible before starting", async ({ page }) => {
  await connect(page);
  await page.getByRole("link", { name: "Voxmancer Live" }).click();
  const persist = page.getByLabel(/Guardar esta sesión al terminar/);
  await expect(persist).not.toBeChecked();
  await persist.check();
  await expect(persist).toBeChecked();
});
