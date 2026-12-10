import { readFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { connect } from "./helpers";

test.skip(
  process.env.VOXMANCER_E2E_ENGINE !== "crispasr-cli",
  "set VOXMANCER_E2E_ENGINE=crispasr-cli and the CrispASR paths to run",
);

test("uploads, plays, edits and restores with the real CrispASR engine", async ({ page }) => {
  const audio = process.env.VOXMANCER_TEST_AUDIO;
  expect(audio).toBeTruthy();

  await connect(page);
  await page.goto("/new");
  await page.getByLabel("Archivo de audio o vídeo").setInputFiles(audio as string);
  await page.getByRole("button", { name: "Iniciar transcripción" }).click();
  await page.waitForURL(/\/jobs\/[0-9a-f]+$/);

  await expect(page.getByRole("button", { name: "Editar segmento 1" })).toBeVisible({
    timeout: 60_000,
  });
  const firstSegment = page.locator(".segment-text").first();
  const original = (await firstSegment.textContent())?.trim() ?? "";
  expect(original.length).toBeGreaterThan(10);

  await page.getByRole("button", { name: "Cargar audio" }).click();
  await expect(page.locator("audio")).toBeVisible({ timeout: 15_000 });

  await page.getByRole("button", { name: "Editar segmento 1" }).click();
  await page.getByLabel("Texto del segmento 1").fill("edición real e2e");
  await page.getByRole("button", { name: "Guardar" }).click();
  await expect(page.getByText("edición real e2e")).toBeVisible();
  await expect(page.getByText(/Original:/)).toContainText(original.slice(0, 30));

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "SRT", exact: true }).click();
  const download = await downloadPromise;
  const path = await download.path();
  expect(path).not.toBeNull();
  expect(readFileSync(path as string, "utf-8")).toContain("edición real e2e");

  await page.getByRole("button", { name: "Restaurar original" }).click();
  await expect(page.getByText(/Original:/)).toHaveCount(0);
});
