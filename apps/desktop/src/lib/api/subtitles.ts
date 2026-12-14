/** 字幕片段与播放器 API。 */

import { request } from "./client";

/** 对齐后的句子片段：texts 按字幕轨 kind 分键；notes 为 AI 翻译的修正说明 */
export interface SegmentOut {
  id: number;
  index: number;
  start: number;
  end: number;
  texts: Record<string, string>;
  notes?: Record<string, string>;
}

/** 获取视频的对齐片段。 */
export function fetchSegments(videoId: number): Promise<SegmentOut[]> {
  return request<SegmentOut[]>(`/videos/${videoId}/segments`);
}

/**
 * 触发字幕对齐（后台任务）。
 * mode: heuristic（默认）/ llm（AI 语义）/ none。
 * correctionMode: llm（微校准，默认）/ ocr（精校准，AI 语义 + 实时 OCR 以 OCR 为准）/ none。
 */
export function alignVideo(
  videoId: number,
  mode: "heuristic" | "llm" | "none" = "heuristic",
  correctionMode: "llm" | "ocr" | "none" = "llm"
): Promise<{ task_id: string }> {
  return request(`/videos/${videoId}/align`, {
    method: "POST",
    body: JSON.stringify({ sentence_mode: mode, correction_mode: correctionMode }),
  });
}

/** 导出字幕。 */
export function exportSubtitles(
  videoId: number,
  kinds: string[],
  format: "srt" | "vtt" | "ass",
  mode: "merged" | "separate"
): Promise<{ files: string[]; downloads: string[] }> {
  return request(`/videos/${videoId}/export`, {
    method: "POST",
    body: JSON.stringify({ kinds, format, mode }),
  });
}
