const ACCESS_TOKEN_KEY = "alpha_access_token";

export function getStoredAccessToken(): string {
  try {
    return localStorage.getItem(ACCESS_TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setStoredAccessToken(token: string): void {
  try {
    if (token) localStorage.setItem(ACCESS_TOKEN_KEY, token);
    else localStorage.removeItem(ACCESS_TOKEN_KEY);
  } catch {
    // ignore storage quota errors
  }
}

export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> | undefined),
  };
  const tok = getStoredAccessToken();
  if (tok) headers["X-Access-Token"] = tok;

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    throw new Error(`API ${res.status}: ${text}`);
  }
  return (await res.json()) as T;
}

export function formatPct(v?: number | null): string {
  if (v === undefined || v === null || Number.isNaN(v)) return "--";
  return `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
}

export function formatYuan(v?: number | null): string {
  if (v === undefined || v === null || Number.isNaN(v)) return "--";
  const abs = Math.abs(v);
  if (abs >= 1e12) return `${(v / 1e12).toFixed(2)}万亿`;
  if (abs >= 1e8) return `${(v / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(v / 1e4).toFixed(1)}万`;
  return v.toFixed(0);
}
