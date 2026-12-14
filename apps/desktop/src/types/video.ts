/** 视频素材相关类型（对应后端 /videos 接口返回）。 */

/** 字幕轨状态标签（对应后端 track_flags） */
export interface TrackFlags {
  original: boolean;
  cc: boolean;
  ocr: boolean;
  asr: boolean;
  ai_translate: boolean;
}

export interface VideoSummary {
  id: number;
  title: string;
  source_type: "bilibili" | "local";
  source_url: string | null;
  /** 分 P 序号（B 站多 P；本地导入/旧数据为 null） */
  part_index: number | null;
  duration: number | null;
  cover_url: string | null;
  /** 是否有视频文件（下载失败时为空，前端据此展示「重新下载」） */
  has_file: boolean;
  /** UP 主昵称（B 站来源；本地导入为空） */
  uploader_name: string | null;
  /** UP 主 mid（批量下载「反推 UP 主」用） */
  uploader_mid: string | null;
  /** 所属专辑 id（null=未归类） */
  album_id: number | null;
  created_at: string | null;
  track_flags: TrackFlags;
  /** 最近一次对齐实际使用的断句方式（heuristic / llm；null=尚未对齐） */
  align_mode: string | null;
  /** AI 断句来源（如 deepseek / openai 等；启发式或降级为 null） */
  align_provider: string | null;
  /** AI 断句校准模式：llm=微校准 / ocr=精校准 / none=无校对（仅 AI 断句成功时非空） */
  align_correction: string | null;
  dictation?: {
    practiced: boolean;
    /** 已练到的 1 基序号 */
    last_index: number;
    total: number;
    percent: number;
  };
}

export interface SubtitleTrackInfo {
  id: number;
  kind: string;
  language: string;
  source: string;
  file_path: string | null;
  created_at: string | null;
}

export interface VideoDetail extends VideoSummary {
  file_path: string | null;
  audio_path: string | null;
  tracks: SubtitleTrackInfo[];
  /** 对齐后的句子片段数（0 = 尚未对齐） */
  segment_count: number;
  /** 基准轨 kind（null = 尚未对齐） */
  base_track_kind: string | null;
}

/** fetch_info 预览结果 */
export interface VideoInfoPreview {
  url: string;
  title: string;
  duration: number | null;
  cover: string | null;
  parts: { index: number; title: string; duration: number | null }[];
  formats: string[];
  subtitles: string[];
  notice: string;
  /** UP 主 mid/昵称（下载时按 UP 主建专辑用） */
  uploader_mid: string | null;
  uploader_name: string | null;
}
