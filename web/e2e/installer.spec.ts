import { expect, test } from "@playwright/test";

// NFR-01 / NFR-15. Exercise the shipped static UI without starting Docker or
// fetching models. The real loopback server is covered in test_installer.py.
test("installer validates settings, retries and delivers the key once", async ({ page }) => {
  const token = "b".repeat(64);
  const status = {
    platform: "Windows", version: "0.1.0a1", port: 8080, threads: 4, model: "q4_k",
    phase: "idle", step: "", error: "", progress: 0, keyAvailable: false,
  };
  let attempts = 0;
  let claims = 0;
  let closed = false;
  const assets = new Map([
    ["/", "../installer/ui/index.html"],
    ["/theme.css", "src/styles/app.css"],
    ["/installer.css", "../installer/ui/installer.css"],
    ["/installer.js", "../installer/ui/installer.js"],
  ]);
  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    expect(url.origin).toBe("http://127.0.0.1:18888");
    const file = assets.get(url.pathname);
    if (file) return route.fulfill({ path: file });
    if (url.pathname === "/favicon.ico") return route.fulfill({ status: 204 });
    expect(req.headers()["x-installer-token"]).toBe(token);
    switch (url.pathname) {
      case "/api/status":
        return route.fulfill({ json: status });
      case "/api/install":
        expect(req.postDataJSON()).toEqual({ port: 8181, threads: 4, model: "q8_0" });
        Object.assign(status, req.postDataJSON());
        if (++attempts === 1) {
          Object.assign(status, { phase: "error", step: "check", error: "port_busy" });
        } else {
          Object.assign(status, { phase: "running", step: "model", error: "", progress: 47 });
        }
        return route.fulfill({ status: 202, json: { ok: true } });
      case "/api/key":
        claims++;
        return route.fulfill({ json: { key: "test-only" } });
      case "/api/close":
        closed = true;
        return route.fulfill({ json: { ok: true } });
      default:
        throw new Error("Unexpected request");
    }
  });

  await page.goto(`http://127.0.0.1:18888/#${token}`);
  await expect(page.locator("#view-config")).toBeVisible();
  expect(new URL(page.url()).hash).toBe("");
  await page.reload();
  await page.locator("#port").fill("80");
  await page.getByText("Continuar").click();
  await expect(page.locator("#port-error")).toBeVisible();
  await page.locator("#port").fill("8181");
  await page.locator("input[value=q8_0]").check();
  await page.getByText("Continuar").click();
  await expect(page.locator("#confirm-model")).toHaveText("Q8_0");
  expect(attempts).toBe(0);
  await page.locator("#confirm-install").click();
  await expect(page.locator("#install-error-code")).toContainText("port_busy");
  await page.locator("#error-retry").click();
  await expect(page.locator("#step-progress")).toHaveAttribute("value", "47");
  Object.assign(status, { phase: "done", step: "start", progress: 100, keyAvailable: true });
  await expect(page.locator("#view-done")).toBeVisible();
  await expect(page.locator("#finish")).toBeDisabled();
  expect(claims).toBe(0);
  await page.locator("#key-reveal").click();
  await expect(page.locator("#key-value")).toHaveAttribute("type", "password");
  await expect(page.locator("#key-value")).toHaveValue("test-only");
  await expect(page.locator("#finish")).toBeDisabled();
  await page.locator("#key-saved").check();
  await page.locator("#finish").click();
  await expect(page.locator("#view-closed")).toBeVisible();
  expect(closed).toBe(true);
  expect(claims).toBe(1);
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
  await expect(page.locator("#key-value")).toHaveValue("");
});
