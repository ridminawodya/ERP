import { describe, expect, it } from "vitest";
import { estimateLine, formatMoney, formatQty, slugify, toNumber, uuid } from "./format";

describe("formatting", () => {
  it("formats money with thousands separators and two decimals", () => {
    expect(formatMoney("1035.0000")).toBe("1,035.00");
    expect(formatMoney("0")).toBe("0.00");
    expect(formatMoney(null)).toBe("0.00");
    expect(formatMoney("-12.5")).toBe("-12.50");
  });
  it("trims pointless decimals from quantities", () => {
    expect(formatQty("100.0000")).toBe("100");
    expect(formatQty("2.5000")).toBe("2.5");
  });
  it("never produces NaN from bad input", () => {
    expect(toNumber("not a number")).toBe(0);
    expect(toNumber(undefined)).toBe(0);
  });
  it("turns a company name into a valid sign-in name", () => {
    expect(slugify("Launch Ltd")).toBe("launch-ltd");
    expect(slugify("  --Café & Co!! ")).toBe("caf-co");
    expect(slugify("x".repeat(80)).length).toBeLessThanOrEqual(40);
  });
  it("generates RFC 4122 version 4 ids", () => {
    expect(uuid()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(uuid()).not.toBe(uuid());
  });
  it("estimates a sales line the same way the server does", () => {
    const { net, tax } = estimateLine("40", "25", "10", "15");
    expect(net).toBeCloseTo(900);
    expect(tax).toBeCloseTo(135);
  });
});
