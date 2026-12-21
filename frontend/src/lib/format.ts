export function toNumber(v: string | number | null | undefined): number {
  const n = typeof v === "number" ? v : Number(v ?? 0);
  return Number.isFinite(n) ? n : 0;
}

/** "1035.0000" -> "1,035.00". The API sends money as strings so no precision is lost. */
export function formatMoney(v: string | number | null | undefined): string {
  return toNumber(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** "100.0000" -> "100", "2.5000" -> "2.5" */
export function formatQty(v: string | number | null | undefined): string {
  return toNumber(v).toLocaleString("en-US", { maximumFractionDigits: 4 });
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

export function statusLabel(status: string): string {
  const s = status.replaceAll("_", " ").toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function slugify(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/g, "");
}

/** crypto.randomUUID needs a secure context (https or localhost); fall back for plain-http LAN use. */
export function uuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** Display-only estimate of a sales line (the server is the source of truth). */
export function estimateLine(qty: string, price: string, discountPct: string, taxPct: string) {
  const net = toNumber(qty) * toNumber(price) * (1 - toNumber(discountPct) / 100);
  const tax = net * (toNumber(taxPct) / 100);
  return { net, tax };
}
