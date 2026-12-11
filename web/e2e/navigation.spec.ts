import { expect, test } from "@playwright/test";

import { connect } from "./helpers";

test("desktop shows the sidebar navigation without the mobile menu button", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await connect(page);

  await expect(page.getByRole("button", { name: "Menú" })).toBeHidden();
  await expect(page.getByRole("link", { name: "Nueva transcripción" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Trabajos", exact: true })).toBeVisible();
});

test("mobile groups the navigation behind a menu that closes after navigating", async ({
  page,
}) => {
  // connect() waits for the sidebar navigation, which only shows on desktop.
  await page.setViewportSize({ width: 1280, height: 900 });
  await connect(page);
  await page.setViewportSize({ width: 390, height: 844 });

  const toggle = page.getByRole("button", { name: "Menú" });
  await expect(toggle).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("link", { name: "Trabajos", exact: true })).toBeHidden();

  await toggle.click();
  await expect(page.getByRole("button", { name: "Cerrar" })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  await page.getByRole("link", { name: "Trabajos", exact: true }).click();

  await expect(page.getByRole("heading", { level: 1, name: "Trabajos" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Menú" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  await expect(page.getByRole("link", { name: "Trabajos", exact: true })).toBeHidden();
});
