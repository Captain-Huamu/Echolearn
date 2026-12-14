/**
 * 后端 API 基础封装。
 * 前端所有后端调用统一走这里，不直接 fetch（架构原则第 3 条）。
 */

/** 后端基础地址：Electron 环境从 preload 读取，纯浏览器开发用默认值。 */
export const API_BASE: string = window.echolearn?.apiBase ?? "http://127.0.0.1:8765";

/** 会话令牌：Electron 主进程每次启动随机生成，经 preload 注入；纯浏览器开发为空。 */
export const API_TOKEN: string = window.echolearn?.apiToken ?? "";

/** WebSocket 基础地址 */
export const WS_BASE: string = API_BASE.replace(/^http/, "ws");

/** 供 multipart 上传等不走 request() 的 fetch 使用：携带令牌的请求头。 */
export function authHeaders(): Record<string, string> {
  return API_TOKEN ? { Authorization: `Bearer ${API_TOKEN}` } : {};
}

/** 给媒体/文件 URL 追加会话令牌查询参数（<video>/<img>/<a> 无法带 Authorization 头）。 */
export function withToken(url: string): string {
  if (!API_TOKEN) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(API_TOKEN)}`;
}

/** 通用请求封装：统一错误提示，不静默失败。 */
export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(API_TOKEN ? { Authorization: `Bearer ${API_TOKEN}` } : {}),
    ...((init?.headers as Record<string, string> | undefined) || {}),
  };
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`请求失败 ${res.status} ${path}：${text || res.statusText}`);
  }
  return (await res.json()) as T;
}
