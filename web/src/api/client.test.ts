import { errorFromPayload, normalizeBaseUrl } from "./client";

describe("api client helpers", () => {
  it("normalizes backend URLs", () => {
    expect(normalizeBaseUrl("  ")).toBe("");
    expect(normalizeBaseUrl("http://127.0.0.1:8080/")).toBe("http://127.0.0.1:8080");
    expect(normalizeBaseUrl("https://example.test///")).toBe("https://example.test");
  });

  it("parses the stable error envelope", () => {
    const error = errorFromPayload(422, {
      error: { code: "unsupported_language", message: "bad language", param: "language" },
    });
    expect(error.status).toBe(422);
    expect(error.code).toBe("unsupported_language");
    expect(error.param).toBe("language");
  });
});
