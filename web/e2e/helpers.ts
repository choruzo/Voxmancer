import { readFileSync } from "node:fs";

import { expect, type Page } from "@playwright/test";

export function apiKey(): string {
  return readFileSync("e2e/.api-key", "utf-8").trim();
}

export function wavBuffer(seconds = 0.5): Buffer {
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

export async function connect(page: Page): Promise<void> {
  await page.goto("/");
  const gate = page.getByRole("heading", { name: "Conectar con el backend" });
  if (await gate.isVisible().catch(() => false)) {
    await page.getByLabel("Clave API").fill(apiKey());
    const remember = page.getByLabel(/Recordar en esta pestaña/);
    if (await remember.isVisible().catch(() => false)) await remember.check();
    await page.getByRole("button", { name: "Conectar" }).click();
  }
  await expect(page.getByRole("navigation", { name: "Navegación principal" })).toBeVisible();
}

export async function uploadClip(page: Page): Promise<string> {
  await page.goto("/new");
  await page.getByLabel("Archivo de audio o vídeo").setInputFiles({
    name: "clip.wav",
    mimeType: "audio/wav",
    buffer: wavBuffer(),
  });
  await page.getByRole("button", { name: "Iniciar transcripción" }).click();
  await page.waitForURL(/\/jobs\/[0-9a-f]+$/);
  return page.url().split("/").pop() ?? "";
}
