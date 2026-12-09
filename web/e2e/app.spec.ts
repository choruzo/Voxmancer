import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

function apiKey(): string {
  return readFileSync("e2e/.api-key", "utf-8").trim();
}

function wavBuffer(seconds = 0.5): Buffer {
  const rate = 16_000;
  const samples = Math.floor(seconds * rate);
  const size = samples * 2;
  const buffer = Buffer.alloc(44 + size);
  buffer.write("RIFF", 0);
  buffer.writeUInt32LE(36 + size, 4);
  buffer.write("WAVE", 8);
  buffer.write("fmt ", 12);
  buffer.writeUInt32LE(16, 16);
  buffer.writeUInt16LE(1, 20);
  buffer.writeUInt16LE(1, 22);
  buffer.writeUInt32LE(rate, 24);
  buffer.writeUInt32LE(rate * 2, 28);
  buffer.writeUInt16LE(2, 32);
  buffer.writeUInt16LE(16, 34);
  buffer.write("data", 36);
  buffer.writeUInt32LE(size, 40);
  return buffer;
}

async function connect(page: Page): Promise<void> {
  await page.goto("/");
  const gate = page.getByRole("heading", { name: "Conectar con el backend" });
  if (await gate.isVisible().catch(() => false)) {
    await page.getByLabel("Clave API").fill(apiKey());
    await page.getByRole("button", { name: "Conectar" }).click();
  }
  await expect(page.getByRole("navigation", { name: "Navegación principal" })).toBeVisible();
}

test("rejects an invalid key and accepts the seeded one", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Conectar con el backend" })).toBeVisible();
  await page.getByLabel("Clave API").fill("vox_invalid_key");
  await page.getByRole("button", { name: "Conectar" }).click();
  await expect(page.getByText("Clave no válida")).toBeVisible();

  await page.getByLabel("Clave API").fill(apiKey());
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
