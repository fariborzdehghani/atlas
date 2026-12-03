export const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH || "";
// An optional cross-origin development API endpoint; production stays same-origin.
export const API =
  (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "") + BASE_PATH;
export function publicAsset(path: string) {
  return BASE_PATH + "/" + path.replace(/^\/+/, "");
}
// Resource URLs returned by the API already include the public path.
// Also accept old application-relative URLs without applying the prefix twice.
export function apiResource(path: string) {
  const internal =
    BASE_PATH && path.startsWith(BASE_PATH + "/api/")
      ? path.slice(BASE_PATH.length)
      : path;
  return API + internal;
}
let csrf = "";
export function setCsrf(value: string) {
  csrf = value;
}
export function uploadWithProgress<T = any>(
  path: string,
  body: FormData,
  onProgress: (fraction: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", API + "/api" + path);
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0)
        onProgress(Math.min(1, event.loaded / event.total));
    };
    xhr.onerror = () =>
      reject(new Error("ارتباط هنگام بارگذاری قطع شد. دوباره تلاش کنید."));
    xhr.onabort = () => reject(new Error("بارگذاری متوقف شد."));
    xhr.onload = () => {
      let data: any;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {}
      if (xhr.status >= 200 && xhr.status < 300 && data) resolve(data);
      else
        reject(
          new Error(
            typeof data?.detail === "string"
              ? data.detail
              : "بارگذاری انجام نشد. دوباره تلاش کنید.",
          ),
        );
    };
    xhr.send(body);
  });
}
export async function api<T = any>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData))
    headers.set("Content-Type", "application/json");
  if (options.method && options.method !== "GET")
    headers.set("X-CSRF-Token", csrf);
  const response = await fetch(API + "/api" + path, {
    ...options,
    headers,
    credentials: "include",
  });
  if (!response.ok) {
    let detail = "ارتباط برقرار نشد. دوباره تلاش کنید.";
    try {
      const data = await response.json();
      detail =
        typeof data.detail === "string"
          ? data.detail
          : "اطلاعات واردشده را بررسی کنید.";
    } catch {}
    throw new Error(detail);
  }
  return response.json();
}
export async function chatStream(
  id: string,
  body: any,
  signal: AbortSignal,
  onEvent: (kind: string, data: any) => void,
) {
  const response = await fetch(API + `/api/conversations/${id}/messages`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const data = await response.json();
    throw new Error(data.detail || "پاسخ دریافت نشد.");
  }
  if (!response.body)
    throw new Error("مرورگر امکان دریافت پاسخ زنده را ندارد.");
  const reader = response.body.getReader(),
    decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split;
      while ((split = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        const type = block
          .split("\n")
          .find((l) => l.startsWith("event: "))
          ?.slice(7);
        const data = block
          .split("\n")
          .filter((l) => l.startsWith("data: "))
          .map((l) => l.slice(6))
          .join("\n");
        if (type && data) onEvent(type, JSON.parse(data));
      }
    }
  } finally {
    reader.releaseLock();
  }
}
export const faNumber = (value: number | string) =>
  String(value).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[+d]);
export const faDate = (date: string) =>
  new Intl.DateTimeFormat("fa-IR", { dateStyle: "medium" }).format(
    new Date(date),
  );
