const API = "";
export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API}${path}`, { credentials: "include", ...options });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail :
      Array.isArray(data.detail) ? data.detail.map((issue: {msg?:string}) => issue.msg).filter(Boolean).join("; ") : "";
    const message = detail || (response.status === 403 ? "Request blocked by the security policy" :
      response.status >= 500 ? "CareerPilot is temporarily unavailable" : "Request failed");
    throw new Error(`${message} (${response.status})`);
  }
  return response.json();
}
export { API };
