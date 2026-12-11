// Minimal fetch wrapper that attaches the bearer token and normalises errors.
import { stripRetiredFields } from "../lib/promptsOnly";

const TOKEN_KEY = "cwi_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const resp = await fetch(path, { ...options, headers });

  if (resp.status === 401) {
    setToken(null);
    if (!path.startsWith("/auth/login") && !path.startsWith("/auth/config")) {
      // Force re-auth on expired/invalid token.
      window.dispatchEvent(new Event("cwi:unauthorized"));
    }
  }

  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(resp.status, detail);
  }

  if (resp.status === 204) return undefined as T;
  // Every report on every screen arrives through this one line, which is why
  // the prompts-only defence sits here rather than in twenty pages. A figure
  // read off Copilot's answer — an outcome, a response count, working time,
  // whether a scheduled run found anything — cannot be measured any more, and
  // an installation whose approved database cleanup has not run yet still holds
  // the old values. Dropping the keys as they arrive means no screen can draw
  // one by accident (`lib/promptsOnly.ts`).
  return stripRetiredFields(await resp.json()) as T;
}

/**
 * Save a file the API generated (currently the CSV exports).
 *
 * Not a plain link: every API route needs the bearer token, and a browser does
 * not attach it to a navigation. So the file is fetched like any other request
 * and handed to the browser as a blob, with the name the server put in
 * Content-Disposition when it sent one.
 */
export async function download(path: string, fallbackName: string): Promise<void> {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const resp = await fetch(path, { headers });
  if (!resp.ok) throw new ApiError(resp.status, resp.statusText);

  const disposition = resp.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const url = URL.createObjectURL(await resp.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = match ? match[1] : fallbackName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Revoked on the next tick: Safari cancels the save if the URL goes first.
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/**
 * Multipart upload (currently only the branding logo).
 *
 * Deliberately does NOT set Content-Type: the browser has to generate the
 * multipart boundary itself, and setting the header by hand produces a body
 * the server cannot parse. Everything else matches `api` above.
 */
export async function upload<T>(path: string, form: FormData): Promise<T> {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const resp = await fetch(path, { method: "POST", body: form, headers });

  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(resp.status, detail);
  }

  return (await resp.json()) as T;
}

/** Multipart PATCH. Same reasoning as `upload` above — the browser must set the
 *  multipart boundary itself. Used for small field updates that FastAPI reads
 *  as Form(...) rather than a JSON body. */
export async function patch<T>(path: string, form: FormData): Promise<T> {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const resp = await fetch(path, { method: "PATCH", body: form, headers });

  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(resp.status, detail);
  }

  return (await resp.json()) as T;
}
