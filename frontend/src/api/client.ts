// Relative paths only, no build-time base URL — the app is always served
// same-origin as the API (2026-08-06 cloud migration: FastAPI serves the
// built frontend and the API from one process/port, and Caddy proxies
// everything on 443 to that same container in production; the Vite dev
// server proxies /api to the backend during local `npm run dev`, see
// vite.config.ts). A build-time absolute URL defaulting to localhost was
// the actual bug that broke this the first time it was tried — see
// internal design notes (not in this public copy)'s v0.5 changelog entry.
const API_PREFIX = "/api";

// Idempotent: some call sites (pages/AgenticChat.tsx and friends) already
// hardcode the full "/api/agentic-chat/..." path themselves, from before
// every router had this prefix. Blindly prepending here would double it.
function withApiPrefix(path: string): string {
  return path === API_PREFIX || path.startsWith(`${API_PREFIX}/`) ? path : `${API_PREFIX}${path}`;
}

function getToken(): string | null {
  return localStorage.getItem("token");
}

export function saveToken(token: string) {
  localStorage.setItem("token", token);
}

export function clearToken() {
  localStorage.removeItem("token");
}

export function isAuthenticated(): boolean {
  return !!getToken();
}

// Real detail shapes this has to handle, surveyed across every
// HTTPException in api/ (2026-07-30): a plain string (every real
// endpoint except one), a Pydantic 422 validation array (framework-
// generated, can happen on any endpoint, not just one place), and one
// object shape ({message, response_recorded, promotion_result} in
// api/routers/agentic_chat.py) — without this, new Error(nonString)
// coerces via toString() to the literal string "[object Object]",
// confirmed reproduced live in Login.tsx before this fix existed.
function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (typeof d === "string" ? d : (d as { msg?: string })?.msg ?? JSON.stringify(d)))
      .join("; ");
  }
  if (detail && typeof detail === "object") {
    const message = (detail as { message?: unknown }).message;
    if (typeof message === "string") return message;
    return JSON.stringify(detail);
  }
  return fallback;
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  isFormData = false
): Promise<T> {
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (body && !isFormData) headers["Content-Type"] = "application/json";

  const res = await fetch(withApiPrefix(path), {
    method,
    headers,
    body: isFormData
      ? (body as FormData)
      : body
      ? JSON.stringify(body)
      : undefined,
  });

  if (res.status === 401) {
    clearToken();
    window.location.href = "/login";
    throw new Error("Unauthorized");
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(extractErrorMessage(err, "Request failed"));
  }

  return res.json() as Promise<T>;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  postForm: <T>(path: string, formData: FormData) =>
    request<T>("POST", path, formData, true),
};
