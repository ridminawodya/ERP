/** Thin fetch wrapper: base URL, bearer token, JSON, idempotency keys and readable errors. */
let baseUrl: string = (import.meta.env.VITE_API_BASE as string | undefined) ?? "/api";
let getToken: () => string | null = () => null;
let onUnauthorized: (() => void) | null = null;

export function configureApi(options: {
  baseUrl?: string;
  getToken?: () => string | null;
  onUnauthorized?: (() => void) | null;
}) {
  if (options.baseUrl !== undefined) baseUrl = options.baseUrl;
  if (options.getToken) getToken = options.getToken;
  if (options.onUnauthorized !== undefined) onUnauthorized = options.onUnauthorized;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export type Params = Record<string, string | number | boolean | null | undefined>;

/** FastAPI sends {"detail": "text"} or, for validation errors, {"detail": [{loc, msg}, ...]}. */
export function errorMessage(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item: { loc?: unknown[]; msg?: string }) => {
          const where = Array.isArray(item.loc) ? item.loc.filter((p) => p !== "body").join(".") : "";
          const msg = item.msg ?? "invalid value";
          return where ? `${where}: ${msg}` : msg;
        })
        .join("; ");
    }
  }
  return `Request failed (${status})`;
}

interface RequestOptions {
  body?: unknown;
  params?: Params;
  idempotencyKey?: string;
}

export async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(options.params ?? {})) {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  }
  const qs = query.toString();

  const headers: Record<string, string> = {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;

  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}${qs ? `?${qs}` : ""}`, {
      method,
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Is the API running?");
  }

  const isJson = response.headers.get("content-type")?.includes("application/json");
  const data: unknown = isJson ? await response.json() : null;

  if (!response.ok) {
    if (response.status === 401 && path !== "/auth/login") onUnauthorized?.();
    throw new ApiError(response.status, errorMessage(data, response.status));
  }
  return data as T;
}

export const api = {
  get: <T>(path: string, params?: Params) => request<T>("GET", path, { params }),
  post: <T>(path: string, body?: unknown, idempotencyKey?: string) =>
    request<T>("POST", path, { body: body ?? {}, idempotencyKey }),
  patch: <T>(path: string, body: unknown) => request<T>("PATCH", path, { body }),
};
