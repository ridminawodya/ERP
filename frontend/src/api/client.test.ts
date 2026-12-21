import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, configureApi, errorMessage } from "./client";
import { mockApi, respond } from "../test/helpers";

afterEach(() => {
  vi.unstubAllGlobals();
  configureApi({ baseUrl: "/api", getToken: () => null, onUnauthorized: null });
});

describe("errorMessage", () => {
  it("passes through a plain detail string", () => {
    expect(errorMessage({ detail: "Insufficient stock" }, 409)).toBe("Insufficient stock");
  });
  it("summarises validation errors with the offending field", () => {
    const body = { detail: [{ loc: ["body", "lines", 0, "quantity"], msg: "Input should be greater than 0" }] };
    expect(errorMessage(body, 422)).toBe("lines.0.quantity: Input should be greater than 0");
  });
  it("falls back to the status code", () => {
    expect(errorMessage(null, 500)).toBe("Request failed (500)");
  });
});

describe("request", () => {
  it("sends the bearer token, JSON body and idempotency key", async () => {
    const calls = mockApi({ "POST /stock/receive": { ok: true } });
    configureApi({ getToken: () => "tok123" });
    await api.post("/stock/receive", { quantity: "5" }, "key-1");
    expect(calls[0].headers.get("authorization")).toBe("Bearer tok123");
    expect(calls[0].headers.get("idempotency-key")).toBe("key-1");
    expect(calls[0].headers.get("content-type")).toBe("application/json");
    expect(calls[0].body).toEqual({ quantity: "5" });
  });

  it("leaves empty query parameters out", async () => {
    const calls = mockApi({ "GET /products": [] });
    await api.get("/products", { q: "", limit: 10, status: undefined });
    expect([...calls[0].query.keys()]).toEqual(["limit"]);
  });

  it("signs the user out when a protected call returns 401, but not a failed login", async () => {
    const onUnauthorized = vi.fn();
    mockApi({ "GET /auth/me": respond(401, { detail: "Not authenticated" }), "POST /auth/login": respond(401, { detail: "Invalid credentials" }) });
    configureApi({ onUnauthorized });
    await expect(api.get("/auth/me")).rejects.toBeInstanceOf(ApiError);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    await expect(api.post("/auth/login", {})).rejects.toThrow("Invalid credentials");
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("explains when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(api.get("/health")).rejects.toMatchObject({ status: 0, message: expect.stringContaining("Cannot reach the server") });
  });
});
