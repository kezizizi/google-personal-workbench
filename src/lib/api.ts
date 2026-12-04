export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) {
    super(message);
  }
}

const csrfSelector = 'meta[name="workbench-csrf"]';
let csrfRefresh: Promise<string> | undefined;

function refreshCsrfToken(): Promise<string> {
  csrfRefresh ??= (async () => {
    const page = await fetch("/", { cache: "no-store", redirect: "error" });
    const html = page.ok ? await page.text() : "";
    const token = new DOMParser().parseFromString(html, "text/html")
      .querySelector<HTMLMetaElement>(csrfSelector)?.content;
    if (!token) throw new Error("无法更新本机写入凭据，请刷新工作台。");
    const meta = document.querySelector<HTMLMetaElement>(csrfSelector) ?? document.createElement("meta");
    meta.name = "workbench-csrf";
    meta.content = token;
    if (!meta.isConnected) document.head.append(meta);
    return token;
  })().finally(() => { csrfRefresh = undefined; });
  return csrfRefresh;
}

async function request<T>(path: string, body?: object, retried = false, signal?: AbortSignal): Promise<T> {
  const token = body && (document.querySelector<HTMLMetaElement>(csrfSelector)?.content || await refreshCsrfToken());
  const response = await fetch(path, {
    cache: "no-store",
    signal,
    ...(body && {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token! },
      body: JSON.stringify(body),
    }),
  });
  const payload = await response.json().catch(() => null);
  if (body && response.status === 403 && payload?.error === "Invalid CSRF token.") {
    // The backend returns this before parsing or executing the request.
    if (!retried) {
      if (document.querySelector<HTMLMetaElement>(csrfSelector)?.content === token) await refreshCsrfToken();
      return request<T>(path, body, true, signal);
    }
    throw new ApiError("本机写入凭据已失效，请刷新工作台后重试。", 403);
  }
  if (!response.ok || !payload) {
    throw new ApiError(payload?.error || `请求失败 · ${response.status}`, response.status, payload?.error_code || payload?.code);
  }
  return payload as T;
}

export const apiGet = <T>(path: string, signal?: AbortSignal) => request<T>(path, undefined, false, signal);
export const apiPost = <T = { ok?: boolean; error?: string }>(path: string, body: object = {}, signal?: AbortSignal) => request<T>(path, body, false, signal);
export const resource = (kind: "sessions" | "waves", id: string) => `/api/${kind}/${encodeURIComponent(id)}`;
export const openSocket = (path: string) => new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}${path}`);
