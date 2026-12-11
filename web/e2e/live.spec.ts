import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { apiKey, connect } from "./helpers";

/**
 * Replace the microphone with a deterministic 220 Hz tone followed by silence.
 * The app still runs its real AudioWorklet, resampler and WebSocket path; only
 * the OS device is synthetic, so CI never depends on a physical microphone.
 */
async function useSyntheticMicrophone(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const synth = async () => {
      const context = new AudioContext();
      await context.resume();
      const rate = context.sampleRate;
      const buffer = context.createBuffer(1, rate * 20, rate);
      const channel = buffer.getChannelData(0);
      for (let index = 0; index < rate * 4; index += 1) {
        channel[index] = 0.2 * Math.sin((2 * Math.PI * 220 * index) / rate);
      }
      const source = context.createBufferSource();
      source.buffer = buffer;
      const destination = context.createMediaStreamDestination();
      source.connect(destination);
      source.start();
      (window as unknown as { __liveAudioContext?: AudioContext }).__liveAudioContext =
        context;
      return destination.stream;
    };
    Object.defineProperty(navigator.mediaDevices, "getUserMedia", {
      configurable: true,
      value: synth,
    });
    Object.defineProperty(navigator.mediaDevices, "enumerateDevices", {
      configurable: true,
      value: async () => [
        { deviceId: "synthetic", kind: "audioinput", label: "Synthetic tone", groupId: "s" },
      ],
    });
  });
}

async function startLive(
  page: Page,
  options: { record?: boolean; partials?: boolean } = {},
): Promise<void> {
  await connect(page);
  await page.goto("/live");
  await expect(page.getByRole("heading", { name: "Voxmancer Live" })).toBeVisible();
  const partials = page.getByLabel(/Resultados provisionales/);
  await expect(partials).not.toBeChecked();
  if (options.partials) await partials.check();
  if (options.record) await page.getByLabel(/Grabar localmente/).check();
  await page.getByRole("button", { name: "Iniciar" }).click();
  await expect(page.getByText("En directo")).toBeVisible({ timeout: 20_000 });
}

test("captures audio, shows partials/finals, pauses, resumes, exports and records", async ({
  page,
}) => {
  await useSyntheticMicrophone(page);
  await startLive(page, { record: true, partials: true });

  await expect(page.locator(".live-partial .badge")).toHaveText("Provisional", {
    timeout: 20_000,
  });
  await page.getByRole("button", { name: "Pausar" }).click();
  await expect(page.getByText("En pausa")).toBeVisible();
  await page.getByRole("button", { name: "Reanudar" }).click();
  await expect(page.getByText("En directo")).toBeVisible();

  await expect(page.getByText("hola mundo").first()).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Detener" }).click();
  await expect(page.getByText("Completado", { exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.locator("audio")).toBeVisible({ timeout: 10_000 });

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "TXT", exact: true }).click();
  const download = await downloadPromise;
  const path = await download.path();
  expect(path).not.toBeNull();
  expect(readFileSync(path as string, "utf-8")).toContain("hola mundo");
});

test("disconnect releases the live session", async ({ page, request }) => {
  await useSyntheticMicrophone(page);
  await startLive(page);
  await page.close();

  const key = apiKey();
  let active = 1;
  let pending = 1;
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const response = await request.get("/api/v1/system", {
      headers: { Authorization: `Bearer ${key}` },
    });
    const payload = await response.json();
    active = payload.live.active_sessions;
    pending = payload.live.pending_connections;
    if (active === 0 && pending === 0) break;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  expect(active).toBe(0);
  expect(pending).toBe(0);
});
