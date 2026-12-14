/** 统计与备份 API。 */

import { API_BASE, request, authHeaders } from "./client";

export interface TrendPoint {
  date: string;
  sentences: number;
  minutes: number;
  avg_score: number | null;
}

export interface StatsOverview {
  days: number;
  trend: TrendPoint[];
  streak_days: number;
  today: {
    sentences: number;
    minutes: number;
    goal_sentences: number;
    goal_minutes: number;
    sentences_done: boolean;
    minutes_done: boolean;
  };
  top_wrong_words: { word: string; count: number }[];
  total_sentences: number;
  total_minutes: number;
}

export function fetchStatsOverview(days = 90): Promise<StatsOverview> {
  return request(`/stats/overview?days=${days}`);
}

/** 导出备份 zip，返回 /media 下载路径。 */
export function exportBackup(includeMedia: boolean): Promise<{ file: string; download: string }> {
  return request(`/backup/export?include_media=${includeMedia}`, { method: "POST" });
}

/** 上传 zip 恢复备份（multipart，不走 json 封装）。 */
export async function importBackup(file: File): Promise<{ restored_from: string }> {
  const form = new FormData();
  form.append("file", file);
  const resp = await window.fetch(`${API_BASE}/backup/import`, { method: "POST", body: form, headers: authHeaders() });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "");
    throw new Error(`恢复失败 ${resp.status}：${text}`);
  }
  return resp.json();
}
