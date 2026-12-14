import { createServer } from "node:http";
import { expect, test } from "@playwright/test";
import { connect, uploadClip } from "./helpers";

test("FR-96/97 follows a citation, remembers tasks and continues a chat locally", async ({ page }) => {
  const calls: string[] = [];
  const server = createServer(async (req, res) => {
    res.setHeader("Content-Type", "application/json");
    if (req.url === "/v1/models") {
      res.end(JSON.stringify({ data: [{ id: "local-test" }] }));
      return;
    }
    let body = "";
    for await (const chunk of req) body += chunk;
    calls.push(body);
    const content = JSON.stringify({
      topics: [{ title: "Saludo", summary: "Se dijo hola.", segment_ids: [0] }],
      action_items: [{ task: "Revisar el saludo", segment_ids: [0] }],
    });
    res.end(JSON.stringify({ choices: [{ message: { content } }] }));
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("Missing test port");
    await connect(page);
    await page.goto("/settings");
    await page.getByLabel("Proveedor", { exact: true }).selectOption("custom");
    await page.getByLabel("URL base", { exact: true }).fill(`http://127.0.0.1:${address.port}/v1`);
    await page.getByText("Probar conexión y listar modelos").click();
    await page.getByLabel("Modelos disponibles").selectOption("local-test");
    await page.getByText("Guardar proveedor").click();
    await expect(page.getByText("Proveedor guardado.")).toBeVisible();
    await uploadClip(page);
    await page.getByRole("button", { name: "Generar", exact: true }).click({ timeout: 30000 });
    const task = page.getByRole("checkbox", { name: "Revisar el saludo" });
    await task.check();
    await expect(task).toBeEnabled();
    await expect(page.getByText("1 de 1", { exact: true })).toBeVisible();
    await page.reload();
    await expect(task).toBeChecked();
    await page.getByRole("button", { name: /Ir a la cita/ }).first().click();
    await expect(page.locator("audio")).toBeVisible();
    await page.getByLabel("Perfil de análisis").selectOption("chat");
    for (const question of ["¿Qué se dijo?", "¿Qué significa?"]) {
      await page.getByLabel("Pregunta", { exact: true }).fill(question);
      await page.getByRole("button", { name: "Preguntar", exact: true }).click();
      await expect(page.getByRole("log").getByText(question, { exact: true })).toBeVisible();
      await expect(page.getByLabel(/Continuar esta conversación/)).toBeChecked();
    }
    await expect(page.getByRole("log").getByText("Se dijo hola.")).toHaveCount(2);
    expect(calls).toHaveLength(3);
    expect(calls[2]).toContain("¿Qué se dijo?");
    expect(calls[2]).toContain("¿Qué significa?");
  } finally {
    server.close();
  }
});
