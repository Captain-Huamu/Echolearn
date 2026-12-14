/** 素材库（视频）API。 */

import type { VideoDetail, VideoInfoPreview, VideoSummary } from "@/types/video";
import { request } from "./client";

/** 视频列表（albumIds 给定时按专辑筛选，供背景播放用）。 */
export function fetchVideos(albumIds?: number[]): Promise<VideoSummary[]> {
  const qs = albumIds && albumIds.length ? `?album_ids=${albumIds.join(",")}` : "";
  return request<VideoSummary[]>(`/videos${qs}`);
}

/** 下载过的视频中的去重 UP 主列表（批量下载「选 UP 主」用）。 */
export function fetchUploaders(): Promise<{ uploader_mid: string; uploader_name: string }[]> {
  return request("/videos/uploaders");
}

/** 视频详情。 */
export function fetchVideo(videoId: number): Promise<VideoDetail> {
  return request<VideoDetail>(`/videos/${videoId}`);
}

/** B 站链接元信息预览。 */
export function fetchVideoInfo(url: string): Promise<VideoInfoPreview> {
  return request<VideoInfoPreview>("/videos/fetch-info", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

/** 创建 B 站下载任务；existed=true 表示同 BV 已入库（不重复下载，无 task_id）。 */
export function downloadVideo(
  url: string,
  partIndex: number,
  quality: string,
  title?: string,
  coverUrl?: string,
  albumId?: number | null
): Promise<{ task_id?: string; video_id: number; existed?: boolean; title?: string }> {
  return request("/videos/download", {
    method: "POST",
    body: JSON.stringify({ url, part_index: partIndex, quality, title, cover_url: coverUrl, album_id: albumId ?? null }),
  });
}

/** 一键下载同一视频的多个分 P（串行，一个父任务）。 */
export function downloadVideoParts(
  url: string,
  partIndexes: number[],
  quality: string,
  title?: string,
  coverUrl?: string,
  albumId?: number | null
): Promise<{ task_id: string }> {
  return request("/videos/download-parts", {
    method: "POST",
    body: JSON.stringify({ url, part_indexes: partIndexes, quality, title, cover_url: coverUrl, album_id: albumId ?? null }),
  });
}

/** 串行重新下载所有「下载失败」（无视频文件）的 B 站记录（一个父任务）。 */
export function redownloadFailed(): Promise<{ task_id: string }> {
  return request("/videos/redownload-failed", { method: "POST" });
}

/** 串行重跑所有「AI 断句失败/未对齐」的视频（断点继续：LLM 欠费恢复后重试）。 */
export function resegmentDegraded(): Promise<{ task_id: string }> {
  return request("/videos/resegment-degraded", { method: "POST" });
}

/** 本地导入（copy=true 复制到 data/videos/，false 引用原路径）。 */
export function importLocalVideo(
  filePath: string,
  copy: boolean
): Promise<{ video_id: number; task_id: string }> {
  return request("/videos/import-local", {
    method: "POST",
    body: JSON.stringify({ file_path: filePath, copy }),
  });
}

/** 删除视频。 */
export function deleteVideo(videoId: number): Promise<{ deleted: number }> {
  return request(`/videos/${videoId}`, { method: "DELETE" });
}

/** 把单个视频移入专辑（albumId=null 表示移回未归类）。 */
export function setVideoAlbum(videoId: number, albumId: number | null): Promise<{ video_id: number; album_id: number | null }> {
  return request(`/videos/${videoId}/album`, {
    method: "PUT",
    body: JSON.stringify({ album_id: albumId }),
  });
}

/** 重新执行 OCR。 */
export function reocrVideo(videoId: number): Promise<{ task_id: string }> {
  return request(`/videos/${videoId}/reocr`, { method: "POST" });
}

/** AI 翻译字幕（direction: auto/zh2en/en2zh），生成 AI 翻译轨。 */
export function translateVideo(
  videoId: number,
  direction: "auto" | "zh2en" | "en2zh" = "auto"
): Promise<{ task_id: string }> {
  return request(`/videos/${videoId}/translate`, {
    method: "POST",
    body: JSON.stringify({ direction }),
  });
}

// ---------- 批量（批次 B） ----------

export interface SpaceVideo {
  id: string;
  title: string;
  duration: number | null;
  url: string;
  /** 已入库（按 BV 号比对素材库） */
  in_library?: boolean;
  /** 该 UP 主已有专辑名（无则 null） */
  album_name?: string | null;
}

/** 拉取 UP 主投稿列表（只拉元数据；含已入库标记与专辑名）。 */
export function fetchSpaceVideos(
  url: string, limit = 50
): Promise<{ uid: string; count: number; videos: SpaceVideo[]; album_name: string | null }> {
  return request("/videos/batch/space-videos", {
    method: "POST",
    body: JSON.stringify({ url, limit }),
  });
}

/** 批量下载（串行，可自动 Whisper）。 */
export function batchDownload(
  urls: string[],
  autoAsr: boolean,
  quality = ""
): Promise<{ task_id: string }> {
  return request("/videos/batch-download", {
    method: "POST",
    body: JSON.stringify({ urls, auto_asr: autoAsr, quality }),
  });
}

/** 批量操作（ocr/transcribe/translate/delete/album；album 需 albumId）。 */
export function batchAction(
  videoIds: number[],
  action: string,
  albumId?: number | null
): Promise<{ task_id: string }> {
  return request("/videos/batch-action", {
    method: "POST",
    body: JSON.stringify({ video_ids: videoIds, action, album_id: albumId ?? null }),
  });
}

/** AI 听写转写（Whisper），生成 en_asr 轨。 */
export function transcribeVideo(
  videoId: number,
  options: { provider?: string; model?: string; language?: string } = {}
): Promise<{ task_id: string }> {
  return request(`/videos/${videoId}/transcribe`, {
    method: "POST",
    body: JSON.stringify({
      provider: options.provider ?? "",
      model: options.model ?? "",
      language: options.language ?? "en",
    }),
  });
}
