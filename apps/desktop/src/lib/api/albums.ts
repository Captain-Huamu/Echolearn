/** 专辑与 cookies API（批次 C）。 */

import { API_BASE, request, authHeaders } from "./client";

export interface Album {
  id: number;
  name: string;
  kind: "uploader" | "manual";
  uploader_mid: string | null;
  video_count: number;
  created_at: string | null;
}

export function fetchAlbums(): Promise<Album[]> {
  return request("/albums");
}

export function createAlbum(name: string): Promise<{ id: number; name: string }> {
  return request("/albums", { method: "POST", body: JSON.stringify({ name }) });
}

/** 按 UP 主创建/复用「UP 主专辑」（kind=uploader，后续该 UP 主视频自动归入）。 */
export function createUploaderAlbum(
  uploaderMid: string,
  name?: string | null
): Promise<{ id: number; name: string; kind: string }> {
  return request("/albums/uploader", {
    method: "POST",
    body: JSON.stringify({ uploader_mid: uploaderMid, name: name ?? null }),
  });
}

export function renameAlbum(id: number, name: string): Promise<{ id: number; name: string }> {
  return request(`/albums/${id}`, { method: "PUT", body: JSON.stringify({ name }) });
}

export function deleteAlbum(id: number): Promise<{ deleted: number }> {
  return request(`/albums/${id}`, { method: "DELETE" });
}

/** 上传 B 站 cookies.txt（multipart）。 */
export async function uploadCookies(file: File): Promise<{ saved: string }> {
  const form = new FormData();
  form.append("file", file);
  const resp = await window.fetch(`${API_BASE}/settings/cookies`, { method: "POST", body: form, headers: authHeaders() });
  if (!resp.ok) throw new Error(`上传失败 ${resp.status}`);
  return resp.json();
}

export function cookiesStatus(): Promise<{ configured: boolean; path: string | null }> {
  return request("/settings/cookies/status");
}

export function deleteCookies(): Promise<{ deleted: boolean }> {
  return request("/settings/cookies", { method: "DELETE" });
}

/** 清空 UP 主空间列表缓存。 */
export function clearSpaceCache(): Promise<{ cleared: boolean }> {
  return request("/settings/clear-space-cache", { method: "POST" });
}
