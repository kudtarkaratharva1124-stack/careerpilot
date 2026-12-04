const API = "";
export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API}${path}`, { credentials: "include", ...options });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(`${data.detail || "Request failed"} (${response.status})`);
  }
  return response.json();
}
export { API };
