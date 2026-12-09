import { ApiError } from "../api/client";
import { errorMessage, isUnauthorized } from "./errors";

describe("error messages", () => {
  it("maps stable backend codes to Spanish copy", () => {
    expect(errorMessage(new ApiError(413, "payload_too_large", "too large"))).toContain(
      "límite",
    );
    expect(errorMessage(new ApiError(410, "result_expired", "expired"))).toContain(
      "caducado",
    );
  });

  it("falls back to the backend message for unknown codes", () => {
    expect(errorMessage(new ApiError(500, "odd", "odd failure"))).toBe("odd failure");
  });

  it("detects unauthorized errors", () => {
    expect(isUnauthorized(new ApiError(401, "unauthorized", "no"))).toBe(true);
    expect(isUnauthorized(new ApiError(403, "forbidden", "no"))).toBe(false);
  });
});
