// Talks to the Python API. The address is fixed at build time (VITE_API_URL).
export const API_URL = (import.meta.env.VITE_API_URL || "http://localhost:8010").replace(/\/$/, "");
const TOKEN_KEY = "pr_token";

export const tokenStore = {
  get: () => { try { return localStorage.getItem(TOKEN_KEY); } catch { return null; } },
  set: (t) => { try { t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY); } catch { /* ignore */ } },
};

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

let onUnauthorized = () => {};
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn; };

export async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  const token = tokenStore.get();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res;
  try {
    res = await fetch(API_URL + path, { method, headers, body: form ?? (body === undefined ? undefined : JSON.stringify(body)) });
  } catch {
    throw new ApiError("Can't reach the server. If it was idle it may take up to a minute to wake up. Please try again.", 0);
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && path !== "/auth/login") onUnauthorized();
    const d = data.detail;
    const msg = typeof d === "string" ? d
      : Array.isArray(d) ? d.map((x) => `${x.loc?.slice(-1)[0] ?? ""}: ${x.msg}`).join("; ")
      : `Something went wrong (${res.status})`;
    throw new ApiError(msg, res.status);
  }
  return data;
}

export const get = (p) => api(p);
export const post = (p, b = {}) => api(p, { method: "POST", body: b });
export const patch = (p, b) => api(p, { method: "PATCH", body: b });
export const del = (p) => api(p, { method: "DELETE" });
export const upload = (p, formData) => api(p, { method: "POST", form: formData });
