import { readFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { apiKey, connect, uploadClip, wavBuffer } from "./helpers";

test("rejects an invalid key and accepts the seeded one", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Conectar con el backend" })).toBeVisible();
  await page.getByLabel("Clave API").fill("vox_invalid_key");
  await page.getByRole("button", { name: "Conectar" }).click();
  await expect(page.getByText("Clave no válida")).toBeVisible();

  await page.getByLabel("Clave API").fill(apiKey());
  await page.getByLabel(/Recordar en esta pestaña/).check();
  await page.getByRole("button", { name: "Conectar" }).click();
  await expect(page.getByRole("navigation", { name: "Navegación principal" })).toBeVisible();
});

test("uploads, views, edits, exports and deletes a transcription", async ({ page }) => {
  await connect(page);
  await page.getByRole("link", { name: "Nueva transcripción" }).click();

  await page.getByLabel("Archivo de audio o vídeo").setInputFiles({
    name: "clip.wav",
    mimeType: "audio/wav",
    buffer: wavBuffer(),
  });
  await expect(page.getByText("clip.wav").first()).toBeVisible();
  await page.getByRole("button", { name: "Iniciar transcripción" }).click();

  await page.waitForURL(/\/jobs\/[0-9a-f]+$/);
  const jobId = page.url().split("/").pop() ?? "";
  expect(jobId).not.toBe("");

  await expect(page.getByRole("heading", { name: "Transcripción" })).toBeVisible();
  await expect(page.getByText("hola mundo").first()).toBeVisible({ timeout: 20_000 });

  await page.getByRole("button", { name: "Cargar audio" }).click();
  await expect(page.locator("audio")).toBeVisible({ timeout: 10_000 });

  await page.getByRole("button", { name: "Editar segmento 1" }).click();
  const editor = page.getByLabel("Texto del segmento 1");
  await editor.fill("texto editado e2e");
  await page.getByRole("button", { name: "Guardar" }).click();
  await expect(page.getByText("texto editado e2e")).toBeVisible();
  await expect(page.getByText(/Original: hola mundo/)).toBeVisible();

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "TXT", exact: true }).click();
  const download = await downloadPromise;
  const path = await download.path();
  expect(path).not.toBeNull();
  expect(readFileSync(path as string, "utf-8")).toContain("texto editado e2e");

  await page.getByRole("link", { name: "Trabajos", exact: true }).click();
  const row = page.getByRole("row", { name: new RegExp(jobId.slice(0, 8)) });
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Eliminar" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Eliminar" }).click();
  await expect(page.getByRole("row", { name: new RegExp(jobId.slice(0, 8)) })).toHaveCount(0);
});

test("cancels a queued job", async ({ page }) => {
  await connect(page);
  const first = await uploadClip(page);
  await expect(page.getByText("hola mundo").first()).toBeVisible({ timeout: 30_000 });
  expect(first).not.toBe("");

  const second = await uploadClip(page);
  await page.getByRole("link", { name: "Trabajos", exact: true }).click();
  const row = page.getByRole("row", { name: new RegExp(second.slice(0, 8)) });
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: /Cancelar/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Solicitar cancelación" }).click();
  await expect(row.getByText("Cancelado")).toBeVisible({ timeout: 10_000 });
});
