export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) {
    super(message);
  }
}

async function request<T>(path: string, body?: object): Promise<T> {
  const token = document.querySelector<HTMLMetaElement>('meta[name="workbench-csrf"]')?.content;
  if (body && !token) throw new Error("本机写入凭据暂不可用，请连接工作台后刷新页面。");
  const response = await fetch(path, {
    cache: "no-store",
    ...(body && {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token! },
      body: JSON.stringify(body),
    }),
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    throw new ApiError(payload?.error || `请求失败 · ${response.status}`, response.status, payload?.error_code || payload?.code);
  }
  return payload as T;
}

export const apiGet = <T>(path: string) => request<T>(path);
export const apiPost = <T = { ok?: boolean; error?: string }>(path: string, body: object = {}) => request<T>(path, body);
export const resource = (kind: "sessions" | "waves", id: string) => `/api/${kind}/${encodeURIComponent(id)}`;
export const openSocket = (path: string) => new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}${path}`);
