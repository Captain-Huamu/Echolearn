/** 背景播放浸泡记录 API（B 项目）。 */

import { request } from "./client";

export interface ImmersionSummary {
  today_seconds: number;
  today_minutes: number;
  streak_days: number;
  total_seconds: number;
}

export function logImmersion(
  videoId: number | null,
  seconds: number
): Promise<{ logged: boolean }> {
  return request("/immersion/log", {
    method: "POST",
    body: JSON.stringify({ video_id: videoId, seconds }),
  });
}

export function fetchImmersionSummary(): Promise<ImmersionSummary> {
  return request("/immersion/summary");
}
